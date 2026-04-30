from pathlib import Path

import tg_client
from services import monitor_rules


VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".webm"}


class MonitorRuntimeService:
    def __init__(self, enqueue_download_task, tg_client_module=None):
        self.enqueue_download_task = enqueue_download_task
        self.tg_client = tg_client_module or tg_client
        self.is_started = False
        self._subscriptions = {}

    def _target_key(self, rule):
        return (rule["target_type"], rule["target_value"])

    async def _get_rule_target(self, rule):
        subscription = self._subscriptions.get(rule["id"])
        if subscription and subscription.get("target_key") == self._target_key(rule):
            return subscription["target"]
        return await self.tg_client.resolve_target(rule["target_type"], rule["target_value"])

    def _infer_media_type(self, message):
        if getattr(message, "photo", None):
            return "photo"

        media = getattr(message, "media", None)
        if getattr(media, "photo", None):
            return "photo"

        file_obj = getattr(message, "file", None)
        ext = (getattr(file_obj, "ext", "") or "").lower()
        if ext in VIDEO_EXTENSIONS:
            return "video"
        if ext:
            return "document"

        if getattr(media, "document", None):
            return "document"
        return None

    def _file_extension(self, message, media_type):
        ext = (getattr(getattr(message, "file", None), "ext", "") or "").strip()
        if ext:
            return ext
        if media_type == "photo":
            return ".jpg"
        if media_type == "video":
            return ".mp4"
        return ""

    def _filename_for_message(self, message, media_type):
        file_obj = getattr(message, "file", None)
        name = getattr(file_obj, "name", None) if file_obj else None
        if name:
            return name
        return f"media_{message.id}{self._file_extension(message, media_type)}"

    def _channel_name(self, target):
        title = getattr(target, "title", None) or getattr(target, "username", None)
        if title:
            return title
        return f"chat_{getattr(target, 'id', 'unknown')}"

    def _record_rule_error(self, rule_id, message):
        monitor_rules.upsert_runtime_state(
            rule_id,
            is_running=False,
            last_scan_at=monitor_rules.runtime_timestamp(),
            last_error=message,
        )
        monitor_rules.update_monitor_rule(rule_id, {"last_error": message})

    def _group_messages(self, messages):
        grouped = []
        handled_group_ids = set()

        for message in sorted(messages, key=lambda item: item.id):
            grouped_id = getattr(message, "grouped_id", None)
            if grouped_id:
                if grouped_id in handled_group_ids:
                    continue
                batch = [item for item in messages if getattr(item, "grouped_id", None) == grouped_id]
                grouped.append(sorted(batch, key=lambda item: item.id))
                handled_group_ids.add(grouped_id)
                continue
            grouped.append([message])

        return grouped

    async def _load_message_batch(self, target, message):
        grouped_id = getattr(message, "grouped_id", None)
        if not grouped_id:
            return [message]

        fetch_grouped = getattr(self.tg_client, "fetch_grouped_messages", None)
        if not fetch_grouped:
            return [message]

        grouped_messages = await fetch_grouped(target, message)
        return grouped_messages or [message]

    async def catch_up_rule(self, rule_id):
        rule = monitor_rules.get_monitor_rule(rule_id)
        if not rule or not rule["enabled"]:
            return 0

        monitor_rules.upsert_runtime_state(
            rule_id,
            is_running=True,
            last_scan_at=monitor_rules.runtime_timestamp(),
            last_error=None,
        )

        try:
            target = await self._get_rule_target(rule)
            limit = rule["catchup_limit"] if rule["catchup_enabled"] else None
            min_id = rule.get("last_checked_message_id")
            messages = await self.tg_client.fetch_messages(target, limit=limit, min_id=min_id)
            queued_count = 0
            last_message_id = min_id

            for batch in self._group_messages(messages):
                for message in batch:
                    last_message_id = max(last_message_id or 0, message.id)
                queued_count += await self.process_message_batch(rule, target, batch)

            monitor_rules.upsert_runtime_state(
                rule_id,
                is_running=False,
                last_scan_at=monitor_rules.runtime_timestamp(),
                last_message_id=last_message_id,
                last_error=None,
            )
            if last_message_id is not None:
                monitor_rules.update_monitor_rule(
                    rule_id,
                    {"last_checked_message_id": last_message_id, "last_error": None},
                )
            return queued_count
        except Exception as exc:
            self._record_rule_error(rule_id, str(exc))
            raise

    async def process_message_batch(self, rule, target, messages):
        media_messages = []
        for message in sorted(messages, key=lambda item: item.id):
            media_type = self._infer_media_type(message)
            if media_type in rule["media_types"]:
                media_messages.append((message, media_type))

        if not media_messages:
            return 0

        if len(media_messages) == 1:
            only_message, only_type = media_messages[0]
            if only_type == "photo" and not getattr(only_message, "grouped_id", None):
                return 0

        queued_count = 0
        for index, (message, media_type) in enumerate(media_messages, start=1):
            queued_count += self._queue_media_message(
                rule=rule,
                target=target,
                message=message,
                media_type=media_type,
                media_index=index,
                media_total=len(media_messages),
            )
        return queued_count

    def _queue_media_message(self, rule, target, message, media_type, media_index, media_total):
        chat_id = getattr(target, "id", rule["target_value"])
        normalized_chat_id = str(chat_id)
        media_key = f"{message.id}:{media_type}"
        if monitor_rules.is_media_processed(rule["id"], normalized_chat_id, message.id, media_key):
            return 0
        if monitor_rules.has_active_download_task(normalized_chat_id, message.id):
            return 0

        extension = self._file_extension(message, media_type)
        filename = self._filename_for_message(message, media_type)
        save_name = monitor_rules.render_save_path(
            rule["save_template"],
            {
                "channel": self._channel_name(target),
                "date": message.date.strftime("%Y-%m-%d"),
                "filename": filename,
                "message_id": message.id,
                "media_type": media_type,
                "ext": extension,
                "index": media_index,
                "total": media_total,
            },
        )
        raw_chat_id = getattr(target, "id", chat_id)
        media_info = {
            "raw_chat_id": raw_chat_id,
            "raw_msg_id": message.id,
            "message_name": filename,
            "type": Path(filename).suffix.lstrip(".") or media_type,
            "origin": {
                "type": "monitor_rule",
                "rule_id": rule["id"],
                "chat_id": str(raw_chat_id),
                "message_id": message.id,
                "media_key": media_key,
            },
        }
        self.enqueue_download_task(f"monitor://rule/{rule['id']}", media_info, save_name)
        monitor_rules.mark_media_processed(
            rule["id"],
            chat_id=normalized_chat_id,
            message_id=message.id,
            media_key=media_key,
            file_path=save_name,
            status="queued",
        )
        monitor_rules.upsert_runtime_state(
            rule["id"],
            last_seen_at=monitor_rules.runtime_timestamp(),
            last_message_id=message.id,
            last_error=None,
        )
        return 1

    async def _subscribe_rule(self, rule):
        existing = self._subscriptions.get(rule["id"])
        target_key = self._target_key(rule)
        if existing and existing.get("target_key") == target_key:
            return existing["target"]
        if existing:
            self.tg_client.unsubscribe_new_messages(existing["handler"])
            self._subscriptions.pop(rule["id"], None)

        target = await self.tg_client.resolve_target(rule["target_type"], rule["target_value"])

        async def handler(event, rule_id=rule["id"], resolved_target=target):
            current_rule = monitor_rules.get_monitor_rule(rule_id)
            if not current_rule or not current_rule["enabled"]:
                return
            message = getattr(event, "message", event)
            batch = await self._load_message_batch(resolved_target, message)
            await self.process_message_batch(current_rule, resolved_target, batch)

        token = self.tg_client.subscribe_new_messages(handler, chats=target)
        self._subscriptions[rule["id"]] = {"handler": token, "target": target, "target_key": target_key}
        monitor_rules.upsert_runtime_state(rule["id"], is_running=True, last_error=None)
        return target

    async def refresh_subscriptions(self):
        enabled_rules = {rule["id"]: rule for rule in monitor_rules.list_monitor_rules(enabled_only=True)}

        for rule_id in list(self._subscriptions):
            if rule_id not in enabled_rules:
                subscription = self._subscriptions.pop(rule_id)
                self.tg_client.unsubscribe_new_messages(subscription["handler"])
                monitor_rules.upsert_runtime_state(rule_id, is_running=False)

        if not self.is_started:
            return

        for rule in enabled_rules.values():
            try:
                await self._subscribe_rule(rule)
            except Exception as exc:
                self._record_rule_error(rule["id"], str(exc))

    async def activate_rule(self, rule_id, run_catchup=True):
        rule = monitor_rules.get_monitor_rule(rule_id)
        if not rule or not rule["enabled"]:
            return False

        await self._subscribe_rule(rule)
        if run_catchup and rule["catchup_enabled"]:
            await self.catch_up_rule(rule_id)
        return True

    async def start(self):
        self.is_started = True
        enabled_rules = monitor_rules.list_monitor_rules(enabled_only=True)
        for rule in enabled_rules:
            try:
                await self.activate_rule(rule["id"], run_catchup=True)
            except Exception as exc:
                self._record_rule_error(rule["id"], str(exc))
        return True

    async def stop(self):
        self.is_started = False
        for rule_id, subscription in list(self._subscriptions.items()):
            self.tg_client.unsubscribe_new_messages(subscription["handler"])
            monitor_rules.upsert_runtime_state(rule_id, is_running=False)
        self._subscriptions.clear()
        return True

import asyncio
from concurrent.futures import TimeoutError as FuturesTimeoutError
import os
import threading
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv
from telethon import TelegramClient, events

from services.telegram_proxy import parse_telegram_proxy_url


load_dotenv()

API_ID = os.getenv("API_ID")
API_HASH = os.getenv("API_HASH")
SESSION_FILE = os.getenv("SESSION_FILE", "session.session")

client = TelegramClient(
    SESSION_FILE,
    API_ID,
    API_HASH,
    proxy=parse_telegram_proxy_url(os.getenv("TELEGRAM_PROXY_URL")),
    device_model="TG Auto Downloader",
    system_version="Windows",
    app_version="1.0.0",
)

telethon_loop = asyncio.new_event_loop()


def start_telethon_loop(loop):
    asyncio.set_event_loop(loop)
    loop.run_forever()


threading.Thread(target=start_telethon_loop, args=(telethon_loop,), daemon=True).start()


def run_async_in_thread(coro, timeout=None):
    future = asyncio.run_coroutine_threadsafe(coro, telethon_loop)
    try:
        return future.result(timeout=timeout)
    except FuturesTimeoutError:
        future.cancel()
        raise


def normalize_target_reference(target_value):
    value = str(target_value or "").strip()
    if not value:
        raise ValueError("群组链接不能为空")

    if value.startswith("@"):
        return value[1:]

    if "://" not in value:
        return value.strip("/")

    parsed = urlparse(value)
    if parsed.netloc not in {"t.me", "www.t.me", "telegram.me", "www.telegram.me"}:
        return value

    path_parts = [part for part in parsed.path.strip("/").split("/") if part]
    if not path_parts:
        raise ValueError("无效的 Telegram 群组链接")

    if path_parts[0] == "c":
        if len(path_parts) < 2:
            raise ValueError("无效的私有群组链接")
        return int(f"-100{path_parts[1]}")

    return path_parts[0]


async def init_client():
    if not API_ID or not API_HASH:
        print("警告: 缺少 API_ID 或 API_HASH 环境变量。")
        return False

    try:
        await client.start()
        me = await client.get_me()
        print(f"Telegram Client Started Successfully! Logged in as {me.username or me.first_name}")
        return True
    except Exception as exc:
        print(f"Failed to start Telegram Client: {exc}")
        return False


async def resolve_target(target_type, target_value):
    del target_type
    normalized = normalize_target_reference(target_value)
    return await client.get_entity(normalized)


async def fetch_messages(target, limit=10, min_id=None):
    if limit in (None, 0):
        messages = []
        async for message in client.iter_messages(target, min_id=min_id or 0, reverse=True):
            messages.append(message)
        return messages

    query = {"limit": limit}
    if min_id:
        query["min_id"] = min_id
    messages = await client.get_messages(target, **query)
    if not messages:
        return []
    if isinstance(messages, list):
        return list(messages)
    return [messages]


async def fetch_grouped_messages(target, message):
    if not getattr(message, "grouped_id", None):
        return [message]

    try:
        history = await client.get_messages(target, limit=20, offset_id=message.id + 10)
    except Exception:
        return [message]

    if not history:
        return [message]

    messages = [item for item in history if getattr(item, "grouped_id", None) == message.grouped_id]
    if not any(item.id == message.id for item in messages):
        messages.append(message)
    return sorted(messages, key=lambda item: item.id)


def subscribe_new_messages(handler, chats=None):
    event_builder = events.NewMessage(chats=chats)
    client.add_event_handler(handler, event_builder)
    return {"handler": handler, "event_builder": event_builder}


def unsubscribe_new_messages(token):
    if not token:
        return
    client.remove_event_handler(token["handler"], token["event_builder"])


def _extract_file_details(message):
    media = getattr(message, "media", None)
    file_obj = getattr(message, "file", None)
    original_name = getattr(file_obj, "name", None) or f"media_{message.id}"
    file_ext = (getattr(file_obj, "ext", "") or "").lstrip(".")
    file_size = 0
    duration_str = ""

    if getattr(media, "document", None):
        document = media.document
        file_size = getattr(document, "size", 0) or 0
        for attr in getattr(document, "attributes", []):
            if hasattr(attr, "file_name") and attr.file_name:
                original_name = attr.file_name
                if "." in original_name:
                    file_ext = original_name.rsplit(".", 1)[-1]
            if hasattr(attr, "duration") and attr.duration:
                minutes, seconds = divmod(int(attr.duration), 60)
                hours, minutes = divmod(minutes, 60)
                duration_str = f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"
    elif getattr(media, "photo", None) or getattr(message, "photo", None):
        file_ext = file_ext or "jpg"
        original_name = f"photo_{message.id}.{file_ext}"
        photo = getattr(media, "photo", None) or getattr(message, "photo", None)
        sizes = []
        for size in getattr(photo, "sizes", []):
            if hasattr(size, "size"):
                sizes.append(size.size)
            elif hasattr(size, "sizes") and isinstance(size.sizes, list):
                sizes.append(max(size.sizes))
        file_size = max(sizes) if sizes else 0

    if "." not in original_name and file_ext:
        original_name = f"{original_name}.{file_ext}"

    return original_name, file_ext or "unknown", file_size, duration_str


async def parse_message(link: str):
    try:
        link = link.split("?")[0]
        parts = link.strip("/").split("/")
        if len(parts) < 2:
            return {"status": "error", "message": "无效的链接格式"}

        msg_id = int(parts[-1])
        chat_id = parts[-2]

        if "c" in parts:
            idx = parts.index("c")
            if len(parts) > idx + 1:
                chat_id = int(f"-100{parts[idx + 1]}")

        message = await client.get_messages(chat_id, ids=msg_id)
        if not message:
            return {"status": "error", "message": "无法获取消息，可能无权访问或链接错误"}
        if not getattr(message, "media", None):
            return {"status": "error", "message": "该消息不包含任何媒体文件"}

        messages_to_process = await fetch_grouped_messages(chat_id, message)
        album_text = next((item.text for item in messages_to_process if getattr(item, "text", None)), "")
        media_list = []

        for index, item in enumerate(messages_to_process, start=1):
            if not getattr(item, "media", None):
                continue

            original_name, file_ext, file_size, duration_str = _extract_file_details(item)
            size_mb = f"{file_size / (1024 * 1024):.1f} MB" if file_size else "Unknown"
            msg_text = getattr(item, "text", None) or album_text or ""
            safe_text = "".join(
                ch for ch in msg_text if ch.isalnum() or ch in (" ", "_", "-", "，", "。", "！", "？", "\n")
            ).strip()
            safe_text = safe_text.replace("\n", " ")
            message_name = f"{safe_text}.{file_ext}" if safe_text else f"media_{item.id}.{file_ext}"

            if len(messages_to_process) > 1:
                base_name = message_name.rsplit(".", 1)[0] if "." in message_name else message_name
                message_name = f"{base_name}_{index}.{file_ext}"

            media_list.append(
                {
                    "id": f"tg_{item.id}",
                    "thumb": "",
                    "original_name": original_name,
                    "message_name": message_name,
                    "type": file_ext,
                    "size": size_mb,
                    "duration": duration_str,
                    "raw_msg_id": item.id,
                    "raw_chat_id": chat_id,
                }
            )

        if not media_list:
            return {"status": "error", "message": "该消息或相册中不包含任何受支持的媒体文件"}

        return {"status": "success", "media": media_list}
    except Exception as exc:
        import traceback

        traceback.print_exc()
        return {"status": "error", "message": f"解析失败: {exc}"}


async def download_media(chat_id, msg_id, save_path, progress_callback=None):
    try:
        message = await client.get_messages(chat_id, ids=msg_id)
        if not message or not getattr(message, "media", None):
            raise Exception("未找到媒体")

        Path(save_path).parent.mkdir(parents=True, exist_ok=True)

        async def internal_progress(current, total):
            if progress_callback:
                await progress_callback(current, total)

        await client.download_media(message, file=save_path, progress_callback=internal_progress)
        return True
    except Exception as exc:
        print(f"下载失败: {exc}")
        return False

import asyncio
import html
import os
import shutil
import signal
import time
from urllib.parse import unquote_plus, urlparse

from pyrogram.errors.exceptions.bad_request_400 import (
    MessageIdInvalid,
    MessageNotModified,
)

import VideoEncoder  # package-level flags (encoding) live here

from .. import (
    LOGGER,
    active_tasks,
    data,
    download_dir,
    download_progress,
    download_retries,
    downloading,
    encode_progress,
    stall_timeout,
    upload_progress,
    video_mimetype,
)
from ..video_utils.audio_selector import AudioSelect
from .direct_link_generator import direct_link_generator
from .display_progress import humanbytes, progress_for_pyrogram
from .encoding import ENCODE_CONCURRENCY, get_media_streams
from .helper import cleanup_task_files, get_zip_folder, handle_encode, handle_extract, handle_url

_bg_tasks: set[asyncio.Task] = set()
# Global cap on concurrent encodes (one per ~2 cores, see encoding.py)
_encode_slots = asyncio.Semaphore(ENCODE_CONCURRENCY)
# Cap the pending queue so anyone can't enqueue unbounded work
MAX_QUEUE = 50


def _spawn(coro):
    """Fire-and-forget task kept alive by the module-level registry."""
    task = asyncio.create_task(coro)
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)
    return task


async def handle_tasks(message, mode):
    try:
        target = message.reply_to_message or message
        fname = None
        if target.video and target.video.file_name:
            fname = target.video.file_name
        elif target.document and target.document.file_name:
            fname = target.document.file_name
        dl_text = (
            f"<b>\U0001f4e5 Downloading:</b> <code>{fname}</code>" if fname else "<b>\U0001f4e5 Downloading...</b>"
        )
        msg = await message.reply_text(dl_text)
        if mode == "tg":
            await tg_task(message, msg)
        elif mode == "url":
            await url_task(message, msg)
        elif mode == "af":
            await af_task(message, msg)
        else:
            await batch_task(message, msg)
    except MessageNotModified:
        pass
    except IndexError:
        return
    except MessageIdInvalid:
        await msg.edit("Download Cancelled!")
    except FileNotFoundError:
        LOGGER.error("[FileNotFoundError]: Maybe due to cancel, hmm")
        import traceback

        LOGGER.error(traceback.format_exc())
    except Exception as e:
        import traceback

        LOGGER.error(traceback.format_exc())
        await message.reply(text=f"Error! <code>{e}</code>")
    finally:
        if message in data:
            data.remove(message)
        # Download slot release + next-task kick is owned by the task body;
        # this fallback only makes sure the queue advances on early returns.
        if not downloading:
            _spawn(_start_next_download())


async def _encode_and_upload(filepath, message, msg, audio_map=None):
    uid = f"{message.chat.id}_{message.id}"
    try:
        VideoEncoder.encoding = True
        task = active_tasks.get(uid)
        if task:
            task["phase"] = "encoding"
        async with _encode_slots:
            await handle_encode(filepath, message, msg, audio_map)
    except Exception as e:
        await message.reply(f"Encode failed: {e}")
    finally:
        VideoEncoder.encoding = False
        if uid in encode_progress:
            del encode_progress[uid]
        if uid in upload_progress:
            del upload_progress[uid]
        active_tasks.pop(uid, None)
        cleanup_task_files(filepath, uid)


def _register_task(message, task_type):
    """Register a task in active_tasks so /status shows it across phases.

    The queue entry (``data``) is dropped once the download finishes
    (``_finish_download``), so without this registry /status would show
    nothing while the encode/upload is running.
    """
    uid = f"{message.chat.id}_{message.id}"
    name = None
    if message.video and message.video.file_name:
        name = message.video.file_name
    elif message.document and message.document.file_name:
        name = message.document.file_name
    elif message.reply_to_message:
        r = message.reply_to_message
        if r.video and r.video.file_name:
            name = r.video.file_name
        elif r.document and r.document.file_name:
            name = r.document.file_name
    elif message.text:
        parts = message.text.split(None, 1)
        if len(parts) > 1:
            name = parts[1].strip().split("|")[0].strip()
    source = None
    try:
        from .message_meta import _get_forward_source

        title, link = _get_forward_source(message)
        if title:
            source = f"{title} ({link})" if link else title
    except Exception:
        pass
    user = message.from_user
    active_tasks[uid] = {
        "phase": "downloading",
        "name": name or "Unknown File",
        "task_type": task_type,
        "user_id": user.id if user else 0,
        "user_name": user.first_name if user else "Unknown",
        "source": source,
    }
    return uid


def _finish_download(message):
    """Release the single download slot and advance the queue."""
    global downloading
    downloading = False
    if message in data:
        data.remove(message)
    _spawn(_start_next_download())


def cancel_all_tasks():
    """Cancel every queued/running job: kill ffmpeg, cancel tasks, empty queue.

    Used by /clear and /clean. Task bodies run their ``finally`` cleanup
    after cancellation (temp files, progress entries), so nothing is left
    behind; the queue is emptied so no next-download is kicked.
    """
    global downloading
    from ..utils.encoding import active_ffmpeg_procs

    # 1) Kill live ffmpeg encodes (process group, as spawned with setsid)
    for uid, proc in list(active_ffmpeg_procs.items()):
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            try:
                proc.kill()
            except Exception:
                pass
    active_ffmpeg_procs.clear()

    # 2) Cancel in-flight download/encode tasks (finally blocks clean up)
    for task in list(_bg_tasks):
        if not task.done():
            task.cancel()

    # 3) Empty the queue so nothing new is spawned from a finishing task
    downloading = False
    VideoEncoder.encoding = False
    data.clear()

    # 4) Drop leftover progress/status/temp files for cancelled jobs
    import glob

    for pattern in ("process_*.txt", "status_*.json", "*.temp"):
        for f in glob.glob(os.path.join(download_dir, pattern)):
            try:
                os.remove(f)
            except OSError:
                pass
    download_progress.clear()
    encode_progress.clear()
    upload_progress.clear()
    active_tasks.clear()


async def tg_task(message, msg):
    _register_task(message, "Telegram Download")
    try:
        filepath = await handle_tg_down(message, msg)
        if filepath:
            await msg.edit("<b>⏳ Encoding...</b>")
            _spawn(_encode_and_upload(filepath, message, msg))
        _finish_download(message)
    except Exception as e:
        await message.reply(f"Download failed: {e}")
        _finish_download(message)


async def af_task(message, msg):
    _register_task(message, "Audio Processing")
    try:
        filepath = await handle_tg_down(message, msg)
        if not filepath:
            await msg.edit("Download failed or no file found.")
            _finish_download(message)
            return

        streams = await asyncio.to_thread(get_media_streams, filepath)
        if not streams:
            await msg.edit("Could not retrieve media streams.")
            _finish_download(message)
            return

        selector = AudioSelect(message._client, message)
        await msg.delete()
        audio_map, _ = await selector.get_buttons(streams)

        if audio_map == -1:
            _finish_download(message)
            return

        msg = await message.reply("Encoding with new audio arrangement...")
        _spawn(_encode_and_upload(filepath, message, msg, audio_map))
        _finish_download(message)
    except Exception as e:
        await message.reply(f"Download/AF failed: {e}")
        _finish_download(message)


async def url_task(message, msg):
    _register_task(message, "Direct Download")
    try:
        filepath = await handle_download_url(message, msg, False)
        if filepath:
            await msg.edit_text("<b>⏳ Encoding...</b>")
            _spawn(_encode_and_upload(filepath, message, msg))
        _finish_download(message)
    except Exception as e:
        await message.reply(f"Download failed: {e}")
        _finish_download(message)


async def batch_task(message, msg):
    _register_task(message, "Batch Process")
    if message.reply_to_message:
        filepath = await handle_tg_down(message, msg, mode="reply")
    else:
        filepath = await handle_download_url(message, msg, True)
    if not filepath:
        await msg.edit("NO ZIP FOUND!")
        return
    if os.path.isfile(filepath):
        path = await get_zip_folder(filepath)
        await handle_extract(filepath)
        if not os.path.isdir(path):
            await msg.edit("extract failed!")
            return
        filepath = path
    if os.path.isdir(filepath):
        path = filepath
    else:
        await msg.edit("Something went wrong, hell!")
        return
    await msg.edit("<b>\U0001f4d5 Encode Started!</b>")
    sentfiles = []
    for dirpath, subdir, files_ in sorted(os.walk(path)):
        for i in sorted(files_):
            msg_ = await message.reply("Encoding")
            filepath = os.path.join(dirpath, i)
            await msg.edit(f"Encode Started!\nEncoding: <code>{i}</code>")
            try:
                async with _encode_slots:
                    url = await handle_encode(filepath, message, msg_)
            except Exception as e:
                await msg_.edit(str(e) + "\n\n Continuing...")
                continue
            else:
                sentfiles.append((i, url))
    text = "\u2728 <b>#EncodedFiles:</b> \n\n"
    quote = None
    first_index = None
    all_amount = 1
    for filename, filelink in sentfiles:
        if filelink:
            atext = f'- <a href="{filelink}">{html.escape(filename)}</a>'
        else:
            atext = f"- {html.escape(filename)} (empty)"
        atext += "\n"
        futtext = text + atext
        if all_amount > 100:
            thing = await message.reply_text(text, quote=quote, disable_web_page_preview=True)
            if first_index is None:
                first_index = thing
            quote = False
            futtext = atext
            all_amount = 1
            await asyncio.sleep(3)
        all_amount += 1
        text = futtext
    if not sentfiles:
        text = "Files: None"
    thing = await message.reply_text(text, quote=quote, disable_web_page_preview=True)
    if first_index is None:
        first_index = thing
    # Clean up the extracted batch directory (per-task, not the shared dirs)
    try:
        shutil.rmtree(path, ignore_errors=True)
    except Exception:
        pass
    await msg.edit(f"Encoded Files! Links: {first_index.link}", disable_web_page_preview=True)


async def _start_next_download():
    global downloading
    if downloading or not data:
        return
    downloading = True
    message = data[0]
    text_content = message.text or message.caption
    if text_content:
        text = text_content.split(None, 1)
        command = text[0].lower()
        if "/ddl" in command:
            await handle_tasks(message, "url")
        elif "/batch" in command:
            await handle_tasks(message, "batch")
        elif "/dl" in command:
            await handle_tasks(message, "tg")
        elif "/af" in command:
            await handle_tasks(message, "af")
        elif message.document or message.video:
            if message.document and message.document.mime_type not in video_mimetype:
                _finish_download(message)
                return
            await handle_tasks(message, "tg")
        else:
            _finish_download(message)
    else:
        if message.document:
            if message.document.mime_type not in video_mimetype:
                _finish_download(message)
                return
        await handle_tasks(message, "tg")


async def handle_download_url(message, msg, batch):
    url = message.text.split(None, 1)[1].strip()
    parsed = urlparse(url)
    if parsed.scheme and parsed.scheme.lower() not in ("http", "https", ""):
        await msg.edit(f"Unsupported URL scheme: {parsed.scheme}")
        return None
    custom_file_name = unquote_plus(os.path.basename(url))

    if "|" in url and not batch:
        url, c_file_name = url.split("|", maxsplit=1)
        url = url.strip()
        if c_file_name:
            custom_file_name = c_file_name.strip()
    elif " " in url and not batch:
        parts = url.split()
        if len(parts) > 1:
            url = parts[0]
            custom_file_name = " ".join(parts[1:])

    direct = await asyncio.to_thread(direct_link_generator, url)
    if direct:
        url = direct

    if not custom_file_name:
        custom_file_name = "downloaded_file"

    safe_name = os.path.basename(custom_file_name)
    if not safe_name:
        safe_name = "downloaded_file"
    # Prefix with the task uid so two concurrent downloads of a file with
    # the same name never clobber each other in the shared download dir.
    path = os.path.join(download_dir, f"{message.chat.id}_{message.id}_{safe_name}")
    filepath = path
    await handle_url(url, filepath, msg)
    return filepath


async def handle_tg_down(message, msg, mode="no_reply"):
    c_time = time.time()

    target_msg = message
    if message.reply_to_message and (message.reply_to_message.video or message.reply_to_message.document):
        target_msg = message.reply_to_message
    elif message.video or message.document:
        target_msg = message
    elif mode == "reply" and message.reply_to_message:
        target_msg = message.reply_to_message
    else:
        if not (message.reply_to_message and (message.reply_to_message.video or message.reply_to_message.document)):
            return None
        target_msg = message.reply_to_message

    max_attempts = download_retries + 1
    task_uid = f"{message.chat.id}_{message.id}"

    # Reject oversized Telegram files before downloading (4 GiB hard cap)
    media = target_msg.video or target_msg.document or target_msg.audio
    if media is not None and media.file_size and media.file_size > 4 * 1024**3:
        await msg.edit("⚠️ File exceeds the 4 GiB download limit.")
        return None

    def _cleanup_temp():
        """Remove temp files left by cancelled downloads for THIS task only."""
        import glob

        for f in glob.glob(os.path.join(download_dir, f"{task_uid}*.temp")):
            try:
                os.remove(f)
            except Exception:
                pass

    for attempt in range(max_attempts):
        if attempt > 0:
            LOGGER.info(f"Retrying download (attempt {attempt + 1}/{max_attempts})")
            await msg.edit(f"<b>Retrying download ({attempt + 1}/{max_attempts})...</b>")
            _cleanup_temp()

        # Track progress for both stall detection AND /status command
        tracker = {"last_bytes": 0, "last_time": time.time()}

        async def progress_wrapper(current, total, ud_type, message_, start, _tracker=tracker):
            if current != _tracker["last_bytes"]:
                _tracker["last_bytes"] = current
                _tracker["last_time"] = time.time()
            # Populate download_progress for /status command
            uid = f"{message.chat.id}_{message.id}"
            speed = (current - _tracker.get("prev_bytes", 0)) / max(
                time.time() - _tracker.get("prev_time", time.time()), 0.1
            )
            if current != _tracker.get("prev_bytes", 0):
                download_progress[uid] = {
                    "current": current,
                    "total": total,
                    "speed": f"{humanbytes(speed)}/s" if speed > 0 else "N/A",
                }
                _tracker["prev_bytes"] = current
                _tracker["prev_time"] = time.time()
            await progress_for_pyrogram(current, total, ud_type, message_, start)

        download_task = asyncio.create_task(
            target_msg.download(
                file_name=os.path.join(download_dir, ""),
                progress=progress_wrapper,
                progress_args=("Downloading...", msg, c_time),
            )
        )

        stalled = False
        try:
            while True:
                done, _ = await asyncio.wait([download_task], timeout=5)
                if download_task in done:
                    path = download_task.result()
                    if path:
                        # Prefix with task uid so concurrent downloads of
                        # same-named files never clobber each other
                        dest = os.path.join(download_dir, f"{task_uid}_{os.path.basename(path)}")
                        try:
                            os.rename(path, dest)
                        except OSError:
                            dest = path
                        return dest
                    stalled = True
                    break

                # Only check stall after first progress update (grace period for connection setup)
                elapsed_since_progress = time.time() - tracker["last_time"]
                if tracker["last_bytes"] > 0 and elapsed_since_progress > stall_timeout:
                    LOGGER.warning(
                        f"Download stalled for {elapsed_since_progress:.0f}s "
                        f"(attempt {attempt + 1}/{max_attempts}), cancelling"
                    )
                    download_task.cancel()
                    try:
                        await download_task
                    except BaseException:
                        pass  # Pyrogram may raise FileNotFoundError during temp cleanup
                    stalled = True
                    break
        except asyncio.CancelledError:
            # Explicit cancellation (e.g. /clear, cancel button): never
            # retry, propagate so the caller's finally/cleanup runs.
            raise
        except Exception as e:
            LOGGER.error(f"Download attempt {attempt + 1} failed: {e}")
            download_task.cancel()
            try:
                await download_task
            except BaseException:
                pass
            if attempt < max_attempts - 1:
                _cleanup_temp()
                continue
            await msg.edit(f"Download failed: {e}")
            return None
        finally:
            # Clean up download_progress entry
            uid = f"{message.chat.id}_{message.id}"
            if uid in download_progress:
                del download_progress[uid]

        if stalled and attempt < max_attempts - 1:
            _cleanup_temp()
            continue

    await msg.edit(f"Download failed after {max_attempts} attempts (stalled)")
    return None

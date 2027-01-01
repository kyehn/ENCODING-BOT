import math
import time

from .. import PROGRESS


async def progress_for_pyrogram(current, total, ud_type, message, start):
    now = time.time()
    diff = now - start
    if round(diff % 5.00) == 0 or current == total:
        try:
            current = current or 0
            total = total or 0
            if total <= 0:
                return
            percentage = current * 100 / total
            speed = current / diff
            elapsed_time = round(diff)
            time_to_completion = round((total - current) / speed) if speed else 0
            estimated_total_time = elapsed_time + time_to_completion
            elapsed_time = TimeFormatter(seconds=elapsed_time)
            estimated_total_time = TimeFormatter(seconds=estimated_total_time)
            progress = "{0}{1}".format(
                "".join(["█" for i in range(math.floor(percentage / 10))]),
                "".join(["░" for i in range(10 - math.floor(percentage / 10))]),
            )
            tmp = progress + PROGRESS.format(
                humanbytes(current),
                humanbytes(total),
                humanbytes(speed) + "/s",
                estimated_total_time if estimated_total_time != "..." else "Calculating",
            )
            await message.edit(text=f"{ud_type}\n{tmp}")
        except Exception:
            pass


_last_url_progress: dict[int, float] = {}


def clear_url_progress(msg):
    """Drop the throttle timestamp for a finished/cancelled download."""
    _last_url_progress.pop(id(msg), None)


async def progress_for_url(downloaded, total, start, msg):
    """Progress display for URL downloads (httpx streaming).

    Throttled to one edit per ~2 seconds to avoid Telegram rate limits.
    """
    try:
        total_length = total or 0
        if total_length <= 0:
            return
        now = time.time()
        last = _last_url_progress.get(id(msg), 0)
        if now - last < 2 and downloaded < total_length:
            return
        _last_url_progress[id(msg)] = now
        percentage = min(downloaded * 100 / total_length, 100)
        speed = downloaded / max(now - start, 0.1)
        time_to_completion = round((total_length - downloaded) / speed) if speed else 0
        estimated_total_time = TimeFormatter(seconds=round(now - start) + time_to_completion)
        progress = "{0}{1}".format(
            "".join(["█" for i in range(math.floor(percentage / 10))]),
            "".join(["░" for i in range(10 - math.floor(percentage / 10))]),
        )
        progress_str = (
            "Downloading\n"
            + progress
            + PROGRESS.format(
                humanbytes(downloaded), humanbytes(total_length), f"{humanbytes(speed)}/s", estimated_total_time
            )
        )
        await msg.edit_text(progress_str)
    except Exception:
        pass


def humanbytes(size):
    """humanize size - handles None, non-numeric, and edge cases safely."""
    try:
        size = float(size)
    except (TypeError, ValueError):
        return ""
    if size <= 0:
        return ""
    power = 1024
    t_n = 0
    power_dict = {0: " ", 1: "K", 2: "M", 3: "G", 4: "T", 5: "P", 6: "E"}
    while size > power and t_n < max(power_dict):
        size /= power
        t_n += 1
    return "{:.2f} {}B".format(size, power_dict.get(t_n, " "))


def TimeFormatter(seconds: float) -> str:
    """humanize time - handles None and negative values."""
    try:
        secs = max(0, int(seconds))
    except (TypeError, ValueError):
        return "0s"
    minutes, secs = divmod(secs, 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    parts = []
    if days:
        parts.append(f"{days}d, ")
    if hours:
        parts.append(f"{hours}h, ")
    if minutes:
        parts.append(f"{minutes}m, ")
    if secs:
        parts.append(f"{secs}s, ")
    result = "".join(parts)
    if result:
        return result[:-2]
    return "0s"

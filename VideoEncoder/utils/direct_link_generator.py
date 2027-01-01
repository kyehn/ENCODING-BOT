"""Direct link generators for supported file hosts.

All hosts are resolved with httpx (no legacy requests/lk21/cloudscraper).
Dead hosts (zippyshare, anonfiles, racaty, fembed, ...) were removed.

SSRF safety: the dispatcher only routes URLs whose hostname exactly matches
(or is a subdomain of) a whitelisted domain.  Host functions never re-extract
URLs from user text, so a crafted string like
``http://127.0.0.1:8080/?x=http://mediafire.com/foo`` can never reach an
internal address.  Every request has an explicit timeout.  Generated direct
links are still re-validated later by ``handle_url`` (public-IP check per hop).
"""

import json
import re
import urllib.parse
from base64 import standard_b64encode
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

_TIMEOUT = httpx.Timeout(connect=10, read=30, write=30, pool=10)


class DirectDownloadLinkException(Exception):
    """No method found for extracting direct download link from the http link"""


def _host_matches(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def direct_link_generator(text_url: str):
    """Resolve a supported host URL to a direct download link.

    Returns ``None`` for anything that is not a whitelisted host, so the
    caller falls back to the normal (SSRF-guarded) download path.
    """
    if "youtube.com" in text_url or "youtu.be" in text_url:
        raise DirectDownloadLinkException("ERROR: NO YTDL")
    if "dood.to" in text_url or "yuudrive." in text_url or "pdisk." in text_url or "nitroflare." in text_url:
        raise DirectDownloadLinkException("ERROR: These Links Are Not Supported")
    if re.search(r"[0-6]:/.*/$", text_url):
        raise DirectDownloadLinkException("ERROR: Bot can't download An Index Folder")
    if "?a=view" in text_url:
        return text_url.replace("?a=view", "")

    parsed = urlparse(text_url)
    host = (parsed.hostname or "").lower()
    if not host or parsed.scheme.lower() not in ("http", "https"):
        return None

    # Exact host / subdomain whitelist — never regex-extract from user text.
    if _host_matches(host, "yadi.sk"):
        return yandex_disk(text_url)
    if _host_matches(host, "mediafire.com"):
        return mediafire(text_url)
    if _host_matches(host, "osdn.net"):
        return osdn(text_url)
    if _host_matches(host, "github.com"):
        return github(text_url)
    if _host_matches(host, "1drv.ms"):
        return onedrive(text_url)
    if _host_matches(host, "pixeldrain.com"):
        return pixeldrain(text_url)
    if _host_matches(host, "1fichier.com"):
        return fichier(text_url)
    if _host_matches(host, "solidfiles.com"):
        return solidfiles(text_url)
    return None


def yandex_disk(url: str) -> str:
    """Yandex.Disk direct links generator
    Based on https://github.com/wldhx/yadisk-direct"""
    api = "https://cloud-api.yandex.net/v1/disk/public/resources/download?public_key={}"
    resp = httpx.get(api.format(url), timeout=_TIMEOUT)
    resp.raise_for_status()
    try:
        return resp.json()["href"]
    except (KeyError, ValueError):
        raise DirectDownloadLinkException("`Error: File not found / Download limit reached`\n")


def mediafire(url: str) -> str:
    """MediaFire direct links generator"""
    page = BeautifulSoup(httpx.get(url, follow_redirects=True, timeout=_TIMEOUT).content, "html.parser")
    info = page.find("a", {"aria-label": "Download file"})
    if info is None or not info.get("href"):
        raise DirectDownloadLinkException("`No MediaFire links found`\n")
    return info["href"]


def osdn(url: str) -> str:
    """OSDN direct links generator"""
    page = BeautifulSoup(httpx.get(url, follow_redirects=True, timeout=_TIMEOUT).content, "html.parser")
    info = page.find("a", {"class": "mirror_link"})
    if info is None or not info.get("href"):
        raise DirectDownloadLinkException("`No OSDN links found`\n")
    text_url = urllib.parse.unquote("https://osdn.net" + info["href"])
    mirrors = page.find("form", {"id": "mirror-select-form"})
    if mirrors is None:
        raise DirectDownloadLinkException("`No OSDN links found`\n")
    urls = []
    for data in mirrors.findAll("tr")[1:]:
        mirror = data.find("input")
        if mirror is None or not mirror.get("value"):
            continue
        urls.append(re.sub(r"m=(.*)&f", f"m={mirror['value']}&f", text_url))
    if not urls:
        raise DirectDownloadLinkException("`No OSDN mirrors found`\n")
    return urls[0]


def github(url: str) -> str:
    """GitHub direct links generator"""
    download = httpx.get(url, follow_redirects=False, timeout=_TIMEOUT)
    try:
        return download.headers["location"]
    except KeyError:
        raise DirectDownloadLinkException("`Error: Can't extract the link`\n")


def onedrive(link: str) -> str:
    """Onedrive direct link generator
    Based on https://github.com/UsergeTeam/Userge"""
    link_without_query = urlparse(link)._replace(query=None).geturl()
    direct_link_encoded = str(standard_b64encode(bytes(link_without_query, "utf-8")), "utf-8")
    direct_link1 = f"https://api.onedrive.com/v1.0/shares/u!{direct_link_encoded}/root/content"
    resp = httpx.head(direct_link1, follow_redirects=False, timeout=_TIMEOUT)
    if resp.status_code != 302:
        raise DirectDownloadLinkException("ERROR: Unauthorized link, the link may be private")
    return resp.headers["location"]


def pixeldrain(url: str) -> str:
    """Based on https://github.com/yash-dk/TorToolkit-Telegram"""
    url = url.strip("/ ")
    file_id = url.split("/")[-1]
    info_link = f"https://pixeldrain.com/api/file/{file_id}/info"
    dl_link = f"https://pixeldrain.com/api/file/{file_id}"
    resp = httpx.get(info_link, timeout=_TIMEOUT)
    try:
        payload = resp.json()
    except ValueError:
        raise DirectDownloadLinkException("ERROR: Can't download from pixeldrain.")
    if payload.get("success"):
        return dl_link
    raise DirectDownloadLinkException(f"ERROR: Cant't download due {payload.get('value', 'unknown')}.")


def fichier(link: str) -> str:
    """1Fichier direct links generator
    Based on https://github.com/Maujar
             https://github.com/Slam-Team/slam-mirrorbot"""
    regex = r"^https?://(?:www\.)?1fichier\.com/\?.+"
    gan = re.match(regex, link)
    if not gan:
        raise DirectDownloadLinkException("ERROR: The link you entered is wrong!")
    if "::" in link:
        pswd = link.rsplit("::", maxsplit=1)[-1]
        url = link.split("::")[-2]
    else:
        pswd = None
        url = link
    try:
        if pswd is None:
            req = httpx.post(url, follow_redirects=True, timeout=_TIMEOUT)
        else:
            pw = {"pass": pswd}
            req = httpx.post(url, data=pw, follow_redirects=True, timeout=_TIMEOUT)
    except Exception:
        raise DirectDownloadLinkException("ERROR: Unable to reach 1fichier server!")
    if req.status_code == 404:
        raise DirectDownloadLinkException("ERROR: File not found/The link you entered is wrong!")
    soup = BeautifulSoup(req.content, "html.parser")
    if soup.find("a", {"class": "ok btn-general btn-orange"}) is not None:
        dl_url = soup.find("a", {"class": "ok btn-general btn-orange"})["href"]
        if dl_url is None:
            raise DirectDownloadLinkException("ERROR: Unable to generate Direct Link 1fichier!")
        return dl_url
    if len(soup.find_all("div", {"class": "ct_warn"})) == 2:
        str_2 = soup.find_all("div", {"class": "ct_warn"})[-1]
        if "you must wait" in str(str_2).lower():
            numbers = [int(word) for word in str(str_2).split() if word.isdigit()]
            if len(numbers) == 0:
                raise DirectDownloadLinkException("ERROR: 1fichier is on a limit. Please wait a few minutes/hour.")
            raise DirectDownloadLinkException(f"ERROR: 1fichier is on a limit. Please wait {numbers[0]} minute.")
        if "protect access" in str(str_2).lower():
            raise DirectDownloadLinkException(
                "ERROR: This link requires a password!\n\n<b>This link requires a password!</b>\n- Insert sign <b>::</b> after the link and write the password after the sign.\n\n<b>Example:</b>\n<code>/mirror https://1fichier.com/?smmtd8twfpm66awbqz04::love you</code>\n\n* No spaces between the signs <b>::</b>\n* For the password, you can use a space!"
            )
        raise DirectDownloadLinkException("ERROR: Error trying to generate Direct Link from 1fichier!")
    if len(soup.find_all("div", {"class": "ct_warn"})) == 3:
        str_1 = soup.find_all("div", {"class": "ct_warn"})[-2]
        str_3 = soup.find_all("div", {"class": "ct_warn"})[-1]
        if "you must wait" in str(str_1).lower():
            numbers = [int(word) for word in str(str_1).split() if word.isdigit()]
            if len(numbers) == 0:
                raise DirectDownloadLinkException("ERROR: 1fichier is on a limit. Please wait a few minutes/hour.")
            raise DirectDownloadLinkException(f"ERROR: 1fichier is on a limit. Please wait {numbers[0]} minute.")
        if "bad password" in str(str_3).lower():
            raise DirectDownloadLinkException("ERROR: The password you entered is wrong!")
        raise DirectDownloadLinkException("ERROR: Error trying to generate Direct Link from 1fichier!")
    raise DirectDownloadLinkException("ERROR: Error trying to generate Direct Link from 1fichier!")


def solidfiles(url: str) -> str:
    """Solidfiles direct links generator
    Based on https://github.com/Xonshiz/SolidFiles-Downloader
    By https://github.com/Jusidama18"""
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_9_4) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/36.0.1985.125 Safari/537.36"
    }
    pageSource = httpx.get(url, headers=headers, follow_redirects=True, timeout=_TIMEOUT).text
    match = re.search(r"viewerOptions'\, (.*?)\);", pageSource)
    if match is None:
        raise DirectDownloadLinkException("ERROR: Could not parse solidfiles page.")
    dl_url = json.loads(match.group(1))["downloadUrl"]
    return dl_url

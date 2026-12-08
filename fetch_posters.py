"""연도별 txt(2026.txt, 2027.txt …)에 있는 작품 포스터를 찾아 posters 폴더에 저장합니다. (API 키 불필요)

사용법:  python fetch_posters.py           -> 포스터가 없는 작품만 받기
         python fetch_posters.py 제목      -> 해당 작품만 다시 받기

찾는 순서: 1) 다음(Daum) 검색 작품 정보  2) 애니는 AniList  3) 위키백과(한국어 문서 → 영문 문서 포스터)
제목이 일치하는 결과만 받습니다. 못 찾았거나 틀렸으면 posters 폴더에
'제목.jpg' 이름으로 원하는 이미지를 직접 넣으면 됩니다.
"""
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parent
OUT = ROOT / "posters"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
WIKI_UA = "watchlog-poster-fetcher/1.0 (personal use)"
SUFFIX = {"영화": " 영화", "애니": " 애니메이션"}
WIKI_WORDS = {"영화": ["영화"], "애니": ["애니메이션", "애니"]}


def safe_name(title: str) -> str:
    """index.html 의 safeName() 과 동일한 규칙"""
    return re.sub(r'[\\/:*?"<>|]', "_", title).strip() + ".jpg"


def norm(s: str) -> str:
    s = urllib.parse.unquote(s or "")
    s = re.sub(r"&[a-z#0-9]+;", "", s)
    return re.sub(r"[\s:：·\-_.,!?'\"()《》<>~X×]", "", s).lower()


def split_season(title):
    m = re.match(r"^(.*?)\s*(\d+)\s*기$", title) or re.match(r"^(.*?[^\d\s])\s*(\d)$", title)
    return (m.group(1).strip(), int(m.group(2))) if m else (title, None)


def year_files():
    """index.html 과 같은 폴더의 연도 파일들 (예: 2026.txt, 2027.txt)"""
    return sorted(f for f in ROOT.glob("*.txt") if re.search(r"(?:^|\D)(?:19|20)\d{2}(?:\D|$)", f.stem))


def items():
    seen = set()
    for f in year_files():
        for cat, title in items_in(f):
            if title not in seen:          # 여러 해에 걸친 작품은 한 번만
                seen.add(title)
                yield cat, title


def items_in(path):
    cat = None
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("# ") and "페이트" in line:
            break
        m = re.match(r"^\*\*V\s+(.+?)\*\*$", line)
        if m:
            cat = m.group(1).strip()
            continue
        if line.startswith("- ") and cat:
            body = re.sub(r"\s+", " ", line[2:].strip().strip("*")).strip()
            title = re.match(r"^(.*?)(?:\s+(\d+))?\s*(v)?$", body).group(1).strip()
            yield cat, title


def get(url, ua=UA):
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Language": "ko-KR,ko;q=0.9"})
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == 4:
                raise
            time.sleep(5 * (attempt + 1))   # 요청 제한 → 잠시 쉬었다가 재시도


# ---------- 1) 다음 검색 ----------
def from_daum(title, cat):
    """다음 통합검색 상단의 '작품 정보' 카드(208x290 포스터)만 사용"""
    core, season = split_season(title)
    base = f"{core} 시즌{season}" if season and season > 1 else core
    for q in (base, base + SUFFIX.get(cat, " 드라마")):
        html = get("https://search.daum.net/search?w=tot&q=" + urllib.parse.quote(q)).decode("utf-8", "ignore")
        time.sleep(0.7)
        m = re.search(r'<img[^>]+src="[^"]*?/thumb/C208x290[^"]*?fname=([^"&]+contentshub[^"&]*)"[^>]*>', html)
        if not m:
            continue
        alt = (re.search(r'alt="([^"]*)"', m.group(0)) or [None, ""])[1]
        a, c = norm(alt), norm(core)
        if not a or not (a == c or a.startswith(c) or (len(a) >= 2 and c.startswith(a))):
            continue
        nums = re.findall(r"\d+", alt[len(core):] if alt.startswith(core) else alt)
        if season and season > 1 and str(season) not in nums:
            continue                         # 시즌 2 이상인데 다른 시즌 포스터면 건너뜀
        if season == 1 and nums and nums != ["1"]:
            continue
        src = urllib.parse.unquote(m.group(1))
        return ("https:" + src if src.startswith("//") else src), "다음: " + alt
    return None, None


# ---------- 애니: AniList (위키백과 영문 제목으로 검색) ----------
def from_anilist(title, cat):
    if cat != "애니":
        return None, None
    core, season = split_season(title)
    d = wiki_api("ko", {"titles": f"{core} (애니메이션)|{core}", "redirects": "1", "prop": "langlinks", "lllang": "en"})
    en = next((p["langlinks"][0]["title"] for p in d["query"]["pages"] if p.get("langlinks")), None)
    if not en:
        return None, None
    en = re.sub(r"\s*\(.*\)$", "", en)
    q = en + (f" {season}" if season and season > 1 else "")
    body = json.dumps({"query": "query($s:String){Page(perPage:1){media(search:$s,type:ANIME){title{romaji} coverImage{extraLarge}}}}",
                       "variables": {"s": q}}).encode()
    req = urllib.request.Request("https://graphql.anilist.co", data=body,
                                 headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        media = json.loads(r.read())["data"]["Page"]["media"]
    if media:
        return media[0]["coverImage"]["extraLarge"], "AniList: " + media[0]["title"]["romaji"]
    return None, None


# ---------- 2) 위키백과 ----------
def wiki_api(lang, params):
    params = {"action": "query", "format": "json", "formatversion": "2", **params}
    url = f"https://{lang}.wikipedia.org/w/api.php?" + urllib.parse.urlencode(params)
    time.sleep(1)
    return json.loads(get(url, WIKI_UA))


def from_wiki(title, cat):
    core, _ = split_season(title)
    words = WIKI_WORDS.get(cat, ["드라마", "텔레비전 드라마"])
    # 정확한 문서명 후보 (넘겨주기 포함) → 없으면 검색
    cands = [f"{core} ({w})" for w in words] + [core]
    d = wiki_api("ko", {"titles": "|".join(cands), "redirects": "1",
                        "prop": "langlinks|pageprops", "lllang": "en", "ppprop": "disambiguation"})
    redir = {r["from"]: r["to"] for r in d["query"].get("redirects", [])}
    normd = {r["from"]: r["to"] for r in d["query"].get("normalized", [])}
    pages = {p["title"]: p for p in d["query"]["pages"]}
    page = None
    for c in cands:
        t = redir.get(normd.get(c, c), normd.get(c, c))
        p = pages.get(t)
        if p and not p.get("missing") and "disambiguation" not in p.get("pageprops", {}):
            page = p
            break
    if not page:
        s = wiki_api("ko", {"generator": "search", "gsrsearch": f"{core} {words[0]}", "gsrlimit": "5",
                            "prop": "langlinks", "lllang": "en"})
        for p in sorted(s.get("query", {}).get("pages", []), key=lambda p: p["index"]):
            base = re.sub(r"\s*\(.*\)$", "", p["title"])
            if norm(base) == norm(core) and any(w in p["title"] for w in words + ["년 영화"]):
                page = p
                break
    if not page or not page.get("langlinks"):
        return None, None
    en = page["langlinks"][0]["title"]
    e = wiki_api("en", {"titles": en, "redirects": "1", "prop": "pageimages",
                        "piprop": "thumbnail", "pithumbsize": "500", "pilicense": "any"})
    for p in e["query"]["pages"]:
        if p.get("thumbnail"):
            return p["thumbnail"]["source"], f"위키백과: {en}"
    return None, None


def main():
    OUT.mkdir(exist_ok=True)
    only = " ".join(sys.argv[1:]).strip()
    found = missing = 0
    for cat, title in items():
        dest = OUT / safe_name(title)
        if only and title != only:
            continue
        if dest.exists() and not only:
            continue
        src = how = None
        for fn in (from_daum, from_anilist, from_wiki):
            try:
                src, how = fn(title, cat)
            except Exception as e:
                print(f"  ! {title} ({fn.__name__}): {e}")
            if src:
                break
        if not src:
            print(f"  [없음] {title}")
            missing += 1
            continue
        try:
            dest.write_bytes(get(src, WIKI_UA if "wikimedia" in src else UA))
            print(f"  [저장] {title:<20} ← {how}")
            found += 1
        except Exception as e:
            print(f"  [실패] {title}: {e}")
            missing += 1
    print(f"\n새로 받은 포스터 {found}개, 못 찾은 작품 {missing}개")


if __name__ == "__main__":
    main()

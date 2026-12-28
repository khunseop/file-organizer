import json, os, re, sys, shutil, threading, queue, datetime
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, font as tkfont

if getattr(sys, "frozen", False):
    BASE = os.path.dirname(sys.executable)
else:
    BASE = os.path.dirname(os.path.abspath(__file__))
RULES_FILE = os.path.join(BASE, "rules.json")
LOGDIR = os.path.join(BASE, "logs")
FALLBACK = "미분류"
DATE_LABELS = {"N": "없음", "M": "월별", "Y": "일별"}
ACTIONS = ("move", "keep", "group")  # group은 미분류만: 이름+시기로 묶어 tasks/연-월
CHECK, UNCHECK, NOCHECK = "☑", "☐", "—"
HINT, MUTED, ERROR = "#5F6368", "#70757A", "#B3261E"  # 안내문, 흐린 행, 오류 (배경 대비 4.5:1 이상)

# 옮기지 않는 파일: 받는 중인 파일, 임시/시스템 파일
SKIP_PREFIXES = ("~$", ".")
SKIP_SUFFIXES = (".crdownload", ".part", ".partial", ".download", ".opdownload", ".tmp")
SKIP_NAMES = {"desktop.ini", "thumbs.db"}
BAD_CHARS = '<>:"/\\|?*'
RESERVED = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}


def new_rule(name="", keywords=None, exts=None, dest="", date="N", action="move", word=False, window=14):
    return {"name": name, "keywords": list(keywords or []), "exts": list(exts or []),
            "dest": dest, "date": date, "action": action, "word": word, "window": window}


def new_project(name="", keywords=None, word=False, status="active"):
    return {"name": name, "keywords": list(keywords or []), "word": word, "status": status,
            "created": f"{datetime.date.today():%Y-%m-%d}", "done": ""}


DEFAULT = {"sources": [], "dst": "", "min_age": 7, "dirs": True,
           "rules": [new_rule(FALLBACK, action="group")], "projects": [],
           "auto": {"time": "12:30"},
           "cleanup": {"staging": "", "output": "", "window": 14, "explode": []}}


# ---------- 설정 ----------
def keyword_list(v):
    """키워드 목록. 예전 형식("a|b" 문자열)도 받는다."""
    items = v.split("|") if isinstance(v, str) else (v or [])
    out = []
    for x in items:
        x = str(x).strip()
        if x and x.lower() not in (o.lower() for o in out):
            out.append(x)
    return out


def ext_list(v):
    """확장자 목록 (점 없이 소문자). 쉼표, 공백, | 로 구분된 문자열도 받는다."""
    items = re.split(r"[|,\s]+", v) if isinstance(v, str) else (v or [])
    out = []
    for x in items:
        x = str(x).strip().lstrip(".").lower()
        if x and x not in out:
            out.append(x)
    return out


def migrate(raw):
    """rules.json 내용을 현재 형식으로 바꾼다. (설정, 안내 문구 목록)"""
    notes = []
    data = json.loads(json.dumps(DEFAULT))
    if raw.get("sources"):
        data["sources"] = [s for s in raw["sources"] if isinstance(s, str) and s.strip()]
    elif raw.get("src"):
        data["sources"] = [raw["src"]]
    data["dst"] = raw.get("dst", "") or ""
    if "min_age" in raw:
        try:
            data["min_age"] = max(0, int(raw["min_age"]))
        except (TypeError, ValueError):
            data["min_age"] = 7
    else:  # 예전 '오늘 수정한 파일 제외' 옵션
        data["min_age"] = 1 if raw.get("skip_today") else 0
    a = raw.get("auto") if isinstance(raw.get("auto"), dict) else {}
    t = str(a.get("time", "12:30"))
    data["auto"] = {"time": t if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t) else "12:30"}
    projects = []
    for x in raw.get("projects", []):
        if not isinstance(x, dict) or not str(x.get("name") or "").strip():
            continue
        pr = new_project(str(x["name"]).strip(), keyword_list(x.get("keywords")), bool(x.get("word", False)),
                         "done" if x.get("status") == "done" else "active")
        pr["created"] = str(x.get("created") or pr["created"])
        pr["done"] = str(x.get("done") or "")
        if pr["keywords"] and not any(q["name"] == pr["name"] for q in projects):
            projects.append(pr)
        else:
            notes.append(f"이름이 겹치거나 키워드가 없는 프로젝트 '{pr['name']}'을 건너뛰었어요.")
    data["projects"] = projects
    data["dirs"] = bool(raw.get("dirs", True))
    c = raw.get("cleanup") if isinstance(raw.get("cleanup"), dict) else {}
    try:
        window = max(1, int(c.get("window", 14)))
    except (TypeError, ValueError):
        window = 14
    data["cleanup"] = {"staging": str(c.get("staging") or ""), "output": str(c.get("output") or ""),
                       "window": window, "explode": [x for x in c.get("explode", []) if isinstance(x, str)]}
    rules, fallback = [], None
    for r in raw.get("rules", []):
        if not isinstance(r, dict):
            continue
        name = str(r.get("name") or r.get("folder") or "").strip()
        if not name:
            notes.append(f"이름이 없는 규칙을 건너뛰었어요: {r}")
            continue
        date = r.get("date", "N")
        action = r.get("action", "move")
        if action not in ACTIONS or (action == "group" and name != FALLBACK):
            action = "move"
        try:
            window = max(1, int(r.get("window", 14)))
        except (TypeError, ValueError):
            window = 14
        rule = new_rule(name, keyword_list(r.get("keywords")),
                        ext_list(r.get("exts", r.get("extensions"))),
                        str(r.get("dest") or ""), date if date in DATE_LABELS else "N",
                        action, bool(r.get("word", False)), window)
        if name == FALLBACK:
            fallback = fallback or rule
        elif any(x["name"] == name for x in rules):
            notes.append(f"같은 이름의 규칙 '{name}'이 또 있어 뒤의 것을 건너뛰었어요.")
        elif not rule["keywords"] and not rule["exts"]:
            notes.append(f"키워드도 확장자도 없는 규칙 '{name}'을 건너뛰었어요.")
        else:
            rules.append(rule)
    if fallback:
        fallback.update(keywords=[], exts=[], word=False)
    rules.append(fallback or new_rule(FALLBACK, action="group"))
    data["rules"] = rules
    return data, notes


def load_settings():
    """(설정, 안내 문구 또는 None)"""
    if not os.path.exists(RULES_FILE):
        return json.loads(json.dumps(DEFAULT)), None
    try:
        with open(RULES_FILE, encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            raise ValueError("최상위가 객체가 아니에요")
    except Exception as e:
        backup = f"{RULES_FILE}.bak-{datetime.datetime.now():%Y%m%d%H%M%S}"
        try:
            shutil.copy2(RULES_FILE, backup)
            kept = f"\n원래 파일은 {os.path.basename(backup)} 로 보관했어요."
        except OSError:
            kept = ""
        return json.loads(json.dumps(DEFAULT)), f"rules.json을 읽지 못해 기본값으로 시작해요.\n{e}{kept}"
    data, notes = migrate(raw)
    return data, ("\n".join(notes) if notes else None)


def save_settings(data):
    tmp = RULES_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, RULES_FILE)


# ---------- 규칙 판단 ----------
def name_error(name):
    if not name:
        return "규칙명을 입력해 주세요."
    bad = [c for c in BAD_CHARS if c in name]
    if bad:
        return f"규칙명에 쓸 수 없는 문자가 있어요: {' '.join(bad)}"
    if name[-1] in ". ":
        return "규칙명은 마침표나 공백으로 끝날 수 없어요."
    if name.lower() in RESERVED:
        return f"'{name}'은 Windows에서 폴더 이름으로 쓸 수 없어요."
    return None


def rule_base(rule, dst):
    """이동 위치. 비었으면 dst/규칙명, 상대경로면 dst 아래."""
    dest = rule["dest"]
    if not dest:
        return os.path.join(dst, rule["name"])
    return dest if os.path.isabs(dest) else os.path.join(dst, dest)


def dest_error(dest):
    """규칙의 이동 위치 검사. 문제가 있으면 안내 문구."""
    if not dest or os.path.isabs(dest):
        return None
    parts = [x for x in re.split(r"[\\/]+", dest) if x]
    if not parts or any(x in (".", "..") for x in parts):
        return "이동 위치에 . 이나 .. 은 쓸 수 없어요."
    for x in parts:
        err = name_error(x)
        if err:
            return "이동 위치의 폴더 이름: " + err.replace("규칙명", "폴더 이름")
    return None


def target_folder(rule, dst, mtime):
    folder = rule_base(rule, dst)
    if rule["date"] == "Y":
        folder = os.path.join(folder, f"{mtime:%Y-%m-%d}_{rule['name']}")
    elif rule["date"] == "M":
        folder = os.path.join(folder, f"{mtime:%Y-%m}")
    return folder


def is_skipped(name):
    low = name.lower()
    return low.startswith(SKIP_PREFIXES) or low.endswith(SKIP_SUFFIXES) or low in SKIP_NAMES


def keyword_test(rule):
    """파일명(소문자)을 받아 키워드가 맞는지 돌려주는 함수. 키워드가 없으면 None."""
    kws = [k.lower() for k in rule["keywords"]]
    if not kws:
        return None
    if rule.get("word"):
        # 영문·숫자가 바로 붙어 있으면 다른 단어로 본다 (FW는 fwd에 안 걸리고 FW_정책, FW정책에는 걸림)
        pats = [re.compile(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])") for k in kws]
        return lambda low: any(p.search(low) for p in pats)
    return lambda low: any(k in low for k in kws)


def compile_rules(rules):
    return [(r, keyword_test(r)) for r in rules]


def match_rule(compiled, name, is_dir):
    low = name.lower()
    ext = "" if is_dir else os.path.splitext(name)[1].lstrip(".").lower()
    for r, test in compiled:
        if test and not test(low):
            continue
        if r["exts"] and (is_dir or ext not in r["exts"]):
            continue
        return r
    return None


def covers(a, b):
    """규칙 a가 규칙 b에 맞는 파일을 전부 먼저 가져가면 True."""
    if a["exts"] and not (b["exts"] and set(b["exts"]) <= set(a["exts"])):
        return False
    if a["keywords"]:
        if not b["keywords"]:
            return False
        ka = [k.lower() for k in a["keywords"]]
        for kb in (k.lower() for k in b["keywords"]):
            if a.get("word"):
                if not (b.get("word") and kb in ka):
                    return False
            elif not any(k in kb for k in ka):
                return False
    return True


def shadowed(rules):
    """{가려진 규칙 번호: 가리는 앞 규칙 이름}"""
    out = {}
    for j, b in enumerate(rules):
        if b["name"] == FALLBACK:
            continue
        for a in rules[:j]:
            if covers(a, b):
                out[j] = a["name"]
                break
    return out


PROJECT_DIR = "project"
ARCHIVE_DIR = os.path.join("archive", "project")


def project_dest(p):
    return os.path.join(PROJECT_DIR if p["status"] == "active" else ARCHIVE_DIR, p["name"])


def project_rules(data, include_done=False):
    """프로젝트를 규칙 모양으로. 규칙보다 먼저 본다."""
    return [dict(new_rule(p["name"], p["keywords"], dest=project_dest(p), word=p["word"]), project=True)
            for p in data.get("projects", []) if p["status"] == "active" or include_done]


def rule_label(r):
    return ("프로젝트: " if r.get("project") else "규칙: ") + r["name"]


def norm(p):
    return os.path.normcase(os.path.abspath(p))


def inside(child, parent):
    return (norm(child) + os.sep).startswith(norm(parent) + os.sep)


def check_settings(data):
    """실행 전 경로 확인. 문제가 있으면 안내 문구, 없으면 None."""
    sources = data["sources"]
    if not sources:
        return "원본 폴더를 하나 이상 추가해 주세요."
    for s in sources:
        if not os.path.isdir(s):
            return f"원본 폴더가 없어요: {s}"
    for i, a in enumerate(sources):
        for b in sources[i + 1:]:
            if inside(a, b) or inside(b, a):
                return f"원본 폴더끼리 서로 안에 있으면 안 돼요:\n{a}\n{b}"
    dst = data["dst"].strip()
    movers = [r for r in project_rules(data) + data["rules"] if r["action"] in ("move", "group")]
    if any(not os.path.isabs(r["dest"]) for r in movers):
        if not dst:
            return "대상 기본폴더를 지정해 주세요. (이동 위치가 비었거나 상대경로인 규칙이 있어요)"
        if not os.path.isabs(dst):
            return f"대상 기본폴더는 전체 경로로 적어 주세요: {dst}"
    for r in movers:
        err = dest_error(r["dest"])
        if err:
            return f"'{r['name']}' 규칙: {err}"
        base = rule_base(r, dst)
        for s in sources:
            if inside(base, s):
                return f"'{r['name']}' 규칙의 이동 위치가 원본 폴더 안에 있어요:\n{base}"
    return None


def make_plan(data):
    """([{rule, hit, path, folder, keep}], [문제])
    프로젝트(진행 중) → 규칙 → 미분류. 미분류가 '묶기'면 이름+시기로 묶어 tasks/연-월."""
    cutoff = datetime.date.today() - datetime.timedelta(days=data.get("min_age", 0))
    fallback = data["rules"][-1]
    compiled = compile_rules(project_rules(data) + data["rules"][:-1])
    plan, problems, pending = [], [], []
    for src in data["sources"]:
        try:
            entries = sorted(os.scandir(src), key=lambda x: x.name.lower())
        except OSError as e:
            problems.append(f"{src}: {e}")
            continue
        for e in entries:
            try:
                is_dir = e.is_dir()
                if (is_dir and not data["dirs"]) or (not is_dir and not e.is_file()):
                    continue
                if is_skipped(e.name):
                    continue
                mtime = datetime.datetime.fromtimestamp(e.stat().st_mtime)
            except OSError as err:
                problems.append(f"{e.path}: {err}")
                continue
            if data.get("min_age", 0) and mtime.date() > cutoff:
                continue
            r = match_rule(compiled, e.name, is_dir) or fallback
            if r["action"] == "group":
                d, _ = detect_date(e.name, [], mtime, is_dir)
                pending.append({"path": e.path, "name": e.name, "date": d})
                continue
            keep = r["action"] == "keep"
            plan.append({"rule": rule_label(r) if r.get("project") else r["name"], "hit": r["name"], "path": e.path,
                         "keep": keep, "folder": "" if keep else target_folder(r, data["dst"], mtime)})
    if pending:
        for label, kind, folder, run in group_runs(pending, data["dst"], datetime.timedelta(days=fallback["window"])):
            for it in run:
                plan.append({"rule": label, "hit": FALLBACK, "path": it["path"], "keep": False, "folder": it["folder"]})
    return plan, problems


def unique_path(folder, name):
    path = os.path.join(folder, name)
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(name)
    i = 1
    while os.path.exists(os.path.join(folder, f"{base} ({i}){ext}")):
        i += 1
    return os.path.join(folder, f"{base} ({i}){ext}")


def missing_dirs(folder):
    """folder를 만들 때 새로 생기는 폴더들 (깊은 것부터)"""
    out, p = [], os.path.abspath(folder)
    while not os.path.exists(p):
        out.append(p)
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    return out


class Log:
    """하루 단위 텍스트 로그. 쓰다 실패해도 작업은 멈추지 않는다."""

    def __init__(self, title):
        self.path = os.path.join(LOGDIR, datetime.date.today().strftime("%Y%m%d") + ".txt")
        self.error = None
        try:
            os.makedirs(LOGDIR, exist_ok=True)
            self.f = open(self.path, "a", encoding="utf-8")
        except OSError as e:
            self.f, self.error = None, str(e)
        self.write(f"===== {datetime.datetime.now():%Y-%m-%d %H:%M:%S} {title} =====")

    def write(self, line):
        if self.f:
            try:
                self.f.write(line + "\n")
                self.f.flush()
            except OSError as e:
                self.error = str(e)

    def close(self):
        if self.f:
            self.f.close()


def run_dir():
    return os.path.join(LOGDIR, "runs")


def lock_path():
    return os.path.join(LOGDIR, "실행중.lock")


def acquire_lock():
    """앱 실행과 자동 실행이 겹치지 않게 한다. 한 시간 넘은 잠금은 남은 찌꺼기로 본다."""
    os.makedirs(LOGDIR, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(lock_path(), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{os.getpid()} {datetime.datetime.now():%Y-%m-%d %H:%M:%S}".encode())
            os.close(fd)
            return True
        except FileExistsError:
            try:
                if datetime.datetime.now().timestamp() - os.path.getmtime(lock_path()) > 3600:
                    os.remove(lock_path())
                    continue
            except OSError:
                pass
            return False
    return False


def release_lock():
    try:
        os.remove(lock_path())
    except OSError:
        pass


def locked(job):
    """job을 잠금 안에서 실행. 이미 다른 실행 중이면 아무것도 하지 않는다."""
    def wrapper(*a, **k):
        try:
            got = acquire_lock()
        except OSError as e:
            return [], "", f"잠금 파일을 만들지 못했어요: {e}"
        if not got:
            return [], "", "다른 정리 작업이 실행 중이라 멈췄어요. 잠시 뒤 다시 해 주세요."
        try:
            return job(*a, **k)
        finally:
            release_lock()
    return wrapper


RUN_KINDS = {"daily": "정리", "cleanup": "대청소", "auto": "자동 정리"}


def run_name(kind):
    """실행 기록 파일 이름: 시각-종류.jsonl"""
    return f"{datetime.datetime.now():%Y%m%d-%H%M%S}-{kind}.jsonl"


@locked
def execute(plan, report=lambda row: None, kind="daily", name=None, stop=None):
    """[(규칙명, 원본, 폴더)]를 옮긴다. 옮긴 내역은 되돌리기용 기록에 한 줄씩 남긴다.
    stop(threading.Event)이 켜지면 그 자리에서 멈춘다. (결과 목록, 로그 경로, 로그 오류)"""
    results = []
    log = Log("실행")
    record = None
    try:
        os.makedirs(run_dir(), exist_ok=True)
        record = open(os.path.join(run_dir(), name or run_name(kind)), "a", encoding="utf-8")
    except OSError as e:
        log.error = log.error or f"되돌리기 기록 실패: {e}"
    try:
        for rule, path, folder in plan:
            if stop and stop.is_set():
                log.write("중지함")
                break
            try:
                if not os.path.lexists(path):
                    row = (rule, path, folder, "없음 (이미 옮겨졌거나 지워짐)")
                else:
                    created = missing_dirs(folder)
                    os.makedirs(folder, exist_ok=True)
                    dest = unique_path(folder, os.path.basename(path))
                    shutil.move(path, dest)
                    row = (rule, path, dest, "완료")
                    if record:
                        record.write(json.dumps({"src": path, "dest": dest, "created": created}, ensure_ascii=False) + "\n")
                        record.flush()
            except Exception as e:
                row = (rule, path, folder, f"실패: {e}")
            results.append(row)
            report(row)
            log.write("\t".join(row))
    finally:
        log.close()
        if record:
            record.close()
            if os.path.getsize(record.name) == 0:
                os.remove(record.name)
    return results, log.path, log.error


def last_run():
    """아직 되돌리지 않은 가장 최근 실행 기록 경로, 없으면 None"""
    try:
        names = sorted(n for n in os.listdir(run_dir()) if n.endswith(".jsonl") and not n.endswith(".undone.jsonl"))
    except OSError:
        return None
    return os.path.join(run_dir(), names[-1]) if names else None


def run_info(path):
    """실행 기록 → (종류 이름, 'YYYY-MM-DD HH:MM'). 종류가 없는 예전 기록은 '정리'"""
    base = os.path.basename(path)[:-len(".jsonl")]
    stamp, kind = base[:15], base[16:]
    when = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]} {stamp[9:11]}:{stamp[11:13]}"
    return RUN_KINDS.get(kind, "정리"), when


def run_list(limit=30):
    """되돌릴 수 있는 실행 기록, 최근 것부터 [(경로, 종류, 시각, 개수)]"""
    try:
        names = sorted((n for n in os.listdir(run_dir()) if n.endswith(".jsonl") and not n.endswith(".undone.jsonl")),
                       reverse=True)[:limit]
    except OSError:
        return []
    out = []
    for n in names:
        path = os.path.join(run_dir(), n)
        try:
            count = len(read_run(path))
        except (OSError, ValueError):
            continue
        out.append((path, *run_info(path), count))
    return out


def read_run(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


@locked
def undo(path, report=lambda row: None):
    """실행 기록 하나를 되돌린다. (결과 목록, 로그 경로, 로그 오류)"""
    items = read_run(path)
    log = Log(f"되돌리기 {os.path.basename(path)}")
    results, created = [], []
    try:
        for it in reversed(items):
            src, dest = it["src"], it["dest"]
            created += it.get("created", [])
            try:
                if not os.path.lexists(dest):
                    state = "건너뜀 (옮긴 파일이 없음)"
                elif os.path.lexists(src):
                    state = "건너뜀 (원래 자리에 같은 이름이 있음)"
                else:
                    os.makedirs(os.path.dirname(src), exist_ok=True)
                    shutil.move(dest, src)
                    state = "되돌림"
            except Exception as e:
                state = f"실패: {e}"
            row = ("되돌리기", src, dest, state)
            results.append(row)
            report(row)
            log.write("\t".join(row))
        for d in sorted(set(created), key=len, reverse=True):
            try:
                os.rmdir(d)  # 비어 있을 때만 지워진다
            except OSError:
                pass
    finally:
        log.close()
    os.replace(path, path[:-len(".jsonl")] + ".undone.jsonl")
    return results, log.path, log.error


# ---------- 대청소 ----------
MIN_YEAR = 2015
DATE_PATTERNS = [  # 위에서부터 먼저 본다
    (re.compile(r"(?<!\d)(20\d{2})[-._ ]?(0[1-9]|1[0-2])[-._ ]?(0[1-9]|[12]\d|3[01])(?!\d)"), "ymd"),
    (re.compile(r"(20\d{2})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일"), "ymd"),
    (re.compile(r"(?<!\d)(\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?!\d)"), "yymmdd"),
    (re.compile(r"(?<!\d)(20\d{2})[-._ ](0[1-9]|1[0-2])(?![-._ ]?\d)"), "ym"),
    (re.compile(r"(20\d{2})\s*년\s*(\d{1,2})\s*월"), "ym"),
]
NOISE = re.compile(r"최최종|최종본?|수정본?|완료본?|초안|사본|복사본|백업|draft|final|copy|backup|회신|답장", re.I)
VERSION = re.compile(r"(?<![a-z])(?:v|ver|rev)\.?\s*\d+(?:\.\d+)*", re.I)
COPY_MARK = re.compile(r"\(\d+\)|사본|복사본|copy|- 복사", re.I)


def find_date(text):
    """글자 안의 날짜. 없으면 None. 6자리(YYMMDD)는 실제 날짜이고 2015년~오늘일 때만."""
    today = datetime.date.today()
    for pat, kind in DATE_PATTERNS:
        for mt in pat.finditer(text):
            g = [int(x) for x in mt.groups()]
            try:
                if kind == "yymmdd":
                    d = datetime.date(2000 + g[0], g[1], g[2])
                elif kind == "ymd":
                    d = datetime.date(g[0], g[1], g[2])
                else:
                    d = datetime.date(g[0], g[1], 1)
            except ValueError:
                continue
            if datetime.date(MIN_YEAR, 1, 1) <= d <= today:
                return datetime.datetime(d.year, d.month, d.day)
    return None


def detect_date(name, parents, mtime, is_dir=False):
    """(날짜, 근거) 파일명 → 위 폴더명(가까운 것부터) → 수정일"""
    d = find_date(name if is_dir else os.path.splitext(name)[0])
    if d:
        return d, "폴더명" if is_dir else "파일명"
    for p in parents:
        d = find_date(p)
        if d:
            return d, "폴더명"
    return mtime, "수정일"


def display_name(name):
    """묶음 이름: 날짜, 버전, (1), 최종 같은 말을 뺀 이름. 남는 게 없으면 None"""
    s = os.path.splitext(name)[0]
    for pat, _ in DATE_PATTERNS:
        s = pat.sub(" ", s)
    s = re.sub(r"\(\d+\)|\[\s*\d+\s*\]", " ", s)
    s = VERSION.sub(" ", s)
    s = NOISE.sub(" ", s)
    s = re.sub(r"[\s_\-]\d{1,2}\s*$", " ", s)
    s = "".join(c for c in s if c not in BAD_CHARS)
    s = re.sub(r"[\s_\-.]+", " ", s).strip(" _-.()[]")
    return s if len(re.sub(r"\W", "", s)) >= 2 else None


def group_key(name):
    d = display_name(name)
    return re.sub(r"[\W_]+", "", d.lower()) if d else None


def file_hash(path, cache):
    st = os.stat(path)
    key = (path, st.st_size, st.st_mtime)
    if key not in cache:
        import hashlib
        h = hashlib.sha1()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        cache[key] = h.hexdigest()
    return cache[key]


def walk_files(top):
    """top 아래 모든 파일 경로 (건너뛸 파일 제외)"""
    for d, dirs, files in os.walk(top):
        dirs[:] = sorted(x for x in dirs if not is_skipped(x))
        for n in sorted(files):
            if not is_skipped(n):
                yield os.path.join(d, n)


def scan_staging(staging, explode, report=lambda text: None):
    """모은 폴더 읽기. (낱개 파일 목록, 묶음 폴더 목록, 문제 목록)
    바로 아래 폴더는 묶음으로 두고, explode에 있는 폴더만 풀어서 안의 파일을 낱개로 본다."""
    loose, bundles, problems = [], [], []

    def add_file(path):
        try:
            st = os.stat(path)
        except OSError as e:
            problems.append(f"{path}: {e}")
            return
        rel = os.path.relpath(path, staging)
        parents = [x for x in reversed(os.path.dirname(rel).replace("\\", "/").split("/")) if x]
        loose.append({"path": path, "rel": rel, "name": os.path.basename(path), "parents": parents,
                      "size": st.st_size, "mtime": datetime.datetime.fromtimestamp(st.st_mtime),
                      "top": rel.replace("\\", "/").split("/")[0] if parents else None})

    for e in sorted(os.scandir(staging), key=lambda x: x.name.lower()):
        if is_skipped(e.name):
            continue
        try:
            if e.is_dir():
                if e.name in explode:
                    for p in walk_files(e.path):
                        add_file(p)
                else:
                    files = []
                    latest = datetime.datetime.fromtimestamp(e.stat().st_mtime)
                    for p in walk_files(e.path):
                        try:
                            st = os.stat(p)
                        except OSError:
                            continue
                        files.append((p, st.st_size))
                        latest = max(latest, datetime.datetime.fromtimestamp(st.st_mtime))
                    bundles.append({"path": e.path, "name": e.name, "files": files, "mtime": latest})
            elif e.is_file():
                add_file(e.path)
        except OSError as err:
            problems.append(f"{e.path}: {err}")
        report(f"읽는 중... 파일 {len(loose) + sum(len(b['files']) for b in bundles)}개")
    return loose, bundles, problems


def find_duplicates(loose, bundles, cache, report=lambda text: None):
    """내용이 같은 파일 찾기. {옮길 낱개 파일 경로: 남기는 파일 경로}
    묶음 폴더 안에 같은 파일이 있으면 그걸 남기고 낱개 쪽을 옮긴다. 묶음 폴더 안 파일은 옮기지 않는다."""
    by_size = {}
    for it in loose:
        if it["size"] > 0:
            by_size.setdefault(it["size"], []).append((it["path"], False, it))
    for b in bundles:
        for p, size in b["files"]:
            if size > 0:
                by_size.setdefault(size, []).append((p, True, None))
    cands = [g for g in by_size.values() if len(g) > 1 and any(not inb for _, inb, _ in g)]
    total, done, out = sum(len(g) for g in cands), 0, {}
    for g in cands:
        by_hash = {}
        for p, inb, it in g:
            try:
                by_hash.setdefault(file_hash(p, cache), []).append((p, inb, it))
            except OSError:
                pass
            done += 1
            if done % 20 == 0:
                report(f"중복 확인 중... {done} / {total}")
        for same in by_hash.values():
            if len(same) < 2:
                continue
            in_bundle = [p for p, inb, _ in same if inb]
            loose_items = [it for _, inb, it in same if not inb]
            if in_bundle:
                keeper = in_bundle[0]
                movers = loose_items
            else:
                loose_items.sort(key=lambda it: (bool(COPY_MARK.search(it["name"])), it["mtime"], len(it["name"])))
                keeper = loose_items[0]["path"]
                movers = loose_items[1:]
            for it in movers:
                out[it["path"]] = keeper
    return out


def build_cleanup(rules, cfg, loose, bundles, dups, projects=()):
    """미리보기용 묶음 목록. 각 묶음: {label, kind, folder, items}
    kind: dup, txt, rule, keep, bundle, group, single"""
    output, window = cfg["output"], datetime.timedelta(days=cfg["window"])
    compiled = compile_rules(project_rules({"projects": list(projects)}, include_done=True)
                             + [r for r in rules if r["name"] != FALLBACK])
    groups, order = {}, []

    def add(label, kind, folder, item):
        if label not in groups:
            groups[label] = {"label": label, "kind": kind, "folder": folder, "items": []}
            order.append(label)
        item["checked"] = kind != "keep"
        groups[label]["items"].append(item)

    pending = []
    for it in loose:
        it = dict(it, kind="file")
        if it["path"] in dups:
            it.update(date=it["mtime"], src="수정일", keeper=dups[it["path"]],
                      folder=os.path.join(output, "_중복", os.path.dirname(it["rel"])))
            add("_중복", "dup", os.path.join(output, "_중복"), it)
            continue
        it["date"], it["src"] = detect_date(it["name"], it["parents"], it["mtime"])
        if it["name"].lower().endswith(".txt"):
            it["folder"] = os.path.join(output, "_텍스트모음")
            add("_텍스트모음", "txt", it["folder"], it)
            continue
        r = match_rule(compiled, it["name"], False)
        if r and r["action"] == "keep":
            it["folder"] = ""
            add(f"그대로 둠: {r['name']}", "keep", "", it)
        elif r:
            it["folder"] = target_folder(r, output, it["date"])
            add(rule_label(r), "rule", rule_base(r, output), it)
        else:
            pending.append(it)

    for b in bundles:
        d, src = detect_date(b["name"], [], b["mtime"], is_dir=True)
        it = {"path": b["path"], "rel": b["name"], "name": b["name"], "parents": [], "kind": "bundle",
              "date": d, "src": src, "count": len(b["files"])}
        r = match_rule(compiled, b["name"], True)
        if r and r["action"] == "keep":
            it["folder"] = ""
            add(f"그대로 둠: {r['name']}", "keep", "", it)
        elif r:
            it["folder"] = target_folder(r, output, d)
            add(rule_label(r), "rule", rule_base(r, output), it)
        else:
            it["folder"] = os.path.join(output, "tasks", f"{d:%Y-%m}")
            add(f"기존 폴더 → tasks/{d:%Y-%m}", "bundle", it["folder"], it)

    for label, kind, folder, run in group_runs(pending, output, window):
        for it in run:
            add(label, kind, folder, it)

    rank = {"dup": 0, "txt": 1, "rule": 2, "keep": 3, "bundle": 4, "group": 5, "single": 6}
    out = [groups[k] for k in order]
    out.sort(key=lambda g: (rank[g["kind"]], not g["label"].startswith("프로젝트"),
                            g["label"] if g["kind"] in ("rule", "keep") else ""))
    return out


def group_runs(pending, output, window):
    """이름이 비슷하고 기간 안에 만든 것끼리 묶는다. [(label, kind, folder, items)]
    kind: group(묶음 폴더) 또는 single(낱개). 각 항목의 folder를 채운다."""
    # 이름이 다른 이름으로 시작하면(4글자 이상) 같은 키로 본다: 방화벽정책검토_재검토 → 방화벽정책검토
    keys = {id(it): group_key(it["name"]) for it in pending}
    roots = {}
    for k in sorted({k for k in keys.values() if k}, key=len):
        roots[k] = next((r for r in roots.values() if len(r) >= 4 and k.startswith(r)), k)
    by_key = {}
    for it in pending:
        by_key.setdefault(roots.get(keys[id(it)]), []).append(it)
    task_groups, singles = [], []
    for key, items in by_key.items():
        items.sort(key=lambda it: it["date"])
        runs, cur = [], [items[0]]
        for it in items[1:]:
            if key and it["date"] - cur[-1]["date"] <= window:
                cur.append(it)
            else:
                runs.append(cur)
                cur = [it]
        runs.append(cur)
        for run in runs:
            (task_groups if key and len(run) > 1 else singles).append(run)
    out, used = [], set()
    for run in sorted(task_groups, key=lambda run: run[0]["date"]):
        month = f"{run[0]['date']:%Y-%m}"
        name = display_name(run[0]["name"])
        base, n = name, 2
        while (month, name.lower()) in used:
            name, n = f"{base} ({n})", n + 1
        used.add((month, name.lower()))
        folder = os.path.join(output, "tasks", month, name)
        for it in run:
            it["folder"] = folder
        out.append((f"tasks/{month}/{name}", "group", folder, run))
    by_month = {}
    for run in singles:
        for it in run:
            by_month.setdefault(f"{it['date']:%Y-%m}", []).append(it)
    for month in sorted(by_month):
        folder = os.path.join(output, "tasks", month)
        for it in by_month[month]:
            it["folder"] = folder
        out.append((f"tasks/{month} (낱개)", "single", folder, by_month[month]))
    return out


def apply_overrides(groups, ov, output):
    """대청소에서 직접 고친 내용(체크, 묶음 이름·합치기)을 새 분석 결과에 다시 적용한다.
    ov = {"checked": {경로: bool}, "group": {경로: 묶음 label}}. (적용한 수, 못 한 수)"""
    by_path = {it["path"]: (g, it) for g in groups for it in g["items"]}
    labels = {g["label"].lower(): g for g in groups}
    applied = missed = 0
    for path, label in ov["group"].items():
        hit = by_path.get(path)
        if not hit or hit[0]["kind"] not in ("group", "single"):
            missed += 1
            continue
        g, it = hit
        tg = labels.get(label.lower())
        if tg is None:
            tg = {"label": label, "kind": "group", "folder": os.path.join(output, *label.split("/")), "items": []}
            groups.append(tg)
            labels[label.lower()] = tg
        elif tg["kind"] != "group":
            missed += 1
            continue
        if tg is not g:
            g["items"] = [x for x in g["items"] if x is not it]
            it["folder"] = tg["folder"]
            tg["items"].append(it)
            by_path[path] = (tg, it)
        applied += 1
    for path, on in ov["checked"].items():
        hit = by_path.get(path)
        if not hit or hit[0]["kind"] == "keep":
            missed += 1
            continue
        hit[1]["checked"] = on
        applied += 1
    for g in groups:
        if g["kind"] == "group":
            g["items"].sort(key=lambda it: it["date"])
    groups[:] = [g for g in groups if g["items"]]
    return applied, missed


def check_cleanup(cfg, rules):
    staging, output = cfg["staging"], cfg["output"]
    if not staging or not os.path.isdir(staging):
        return "모은 폴더를 지정해 주세요."
    if not output or not os.path.isabs(output):
        return "결과 폴더를 전체 경로로 지정해 주세요."
    if inside(output, staging) or inside(staging, output):
        return "모은 폴더와 결과 폴더는 서로 안에 있으면 안 돼요."
    for r in rules:
        if r["name"] == FALLBACK or r["action"] != "move":
            continue
        err = dest_error(r["dest"])
        if err:
            return f"'{r['name']}' 규칙: {err}"
        if inside(rule_base(r, output), staging):
            return f"'{r['name']}' 규칙의 이동 위치가 모은 폴더 안에 있어요."
    return None


def write_csv(path, header, rows):
    import csv
    os.makedirs(os.path.dirname(path), exist_ok=True)
    new = not os.path.exists(path)
    with open(path, "a", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(header)
        w.writerows(rows)


def execute_cleanup(groups, output, report=lambda row: None, stop=None):
    """체크된 항목을 옮기고 중복·텍스트 목록을 남긴다."""
    todo, info = [], {}
    for g in groups:
        for it in g["items"]:
            if it["checked"] and g["kind"] != "keep":
                todo.append((g["label"], it["path"], it["folder"]))
                info[it["path"]] = (g["kind"], it)
    results, log, log_err = execute(todo, report, kind="cleanup", stop=stop)
    dup_rows, txt_rows = [], []
    for label, src, dest, state in results:
        if state != "완료":
            continue
        kind, it = info[src]
        if kind == "dup":
            dup_rows.append([src, dest, it["keeper"], it["size"]])
        elif kind == "txt":
            txt_rows.append([dest, src, f"{it['date']:%Y-%m-%d}", it["src"]])
    try:
        if dup_rows:
            write_csv(os.path.join(output, "_중복", "중복목록.csv"), ["원래 위치", "옮긴 위치", "남긴 파일", "크기"], dup_rows)
        if txt_rows:
            write_csv(os.path.join(output, "_텍스트모음", "텍스트목록.csv"), ["옮긴 위치", "원래 위치", "날짜", "날짜 근거"], txt_rows)
    except OSError as e:
        log_err = (log_err + " / " if log_err else "") + f"목록 저장 실패: {e}"
    return results, log, log_err


# ---------- 자동 실행 ----------
TASK_NAME = "FileOrganizer 자동 정리"


def auto_command():
    """작업 스케줄러가 실행할 명령"""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --auto'
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    exe = pyw if os.path.exists(pyw) else sys.executable
    return f'"{exe}" "{os.path.abspath(__file__)}" --auto'


def schtasks(*args):
    """(성공 여부, 출력)"""
    import subprocess
    try:
        r = subprocess.run(["schtasks", *args], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as e:
        return False, str(e)
    out = (r.stdout or b"") + (r.stderr or b"")
    for enc in ("utf-8", "cp949"):
        try:
            text = out.decode(enc)
            break
        except UnicodeDecodeError:
            text = out.decode("utf-8", "replace")
    return r.returncode == 0, text.strip()


def schedule_args(time):
    return ["/Create", "/F", "/TN", TASK_NAME, "/TR", auto_command(), "/SC", "DAILY", "/ST", time]


def auto_last_path():
    return os.path.join(LOGDIR, "자동정리_마지막.json")


def write_auto_last(moved=0, failed=0, problems=0, error="", run=""):
    """마지막 자동 정리 결과를 남긴다. 앱을 열면 이걸 보여준다."""
    info = {"time": f"{datetime.datetime.now():%Y-%m-%d %H:%M}", "moved": moved, "failed": failed,
            "problems": problems, "error": error, "run": run, "seen": False}
    try:
        os.makedirs(LOGDIR, exist_ok=True)
        with open(auto_last_path(), "w", encoding="utf-8") as f:
            json.dump(info, f, ensure_ascii=False)
    except OSError:
        pass


def read_auto_last():
    try:
        with open(auto_last_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def auto_run():
    """창 없이 한 번 정리한다 (작업 스케줄러용). 결과는 로그와 자동정리_마지막.json에 남는다."""
    data, notice = load_settings()
    err = check_settings(data)
    if notice or err:
        log = Log("자동 실행")
        for line in filter(None, (notice, err)):
            log.write(line.replace("\n", " "))
        log.close()
        if err:
            write_auto_last(error=err.replace("\n", " "))
            return 1
    plan, problems = make_plan(data)
    todo = [(it["rule"], it["path"], it["folder"]) for it in plan if not it["keep"]]
    if problems:
        log = Log("자동 실행 - 읽지 못한 항목")
        for line in problems:
            log.write(line)
        log.close()
    if not todo:
        write_auto_last(problems=len(problems))
        return 0
    name = run_name("auto")
    results, log, log_err = execute(todo, kind="auto", name=name)
    if log_err and not results:
        log = Log("자동 실행")
        log.write(log_err)
        log.close()
        write_auto_last(problems=len(problems), error=log_err)
        return 1
    moved = sum(1 for r in results if r[3] == "완료")
    failed = sum(1 for r in results if r[3].startswith("실패"))
    write_auto_last(moved, failed, len(problems), run=name if moved else "")
    return 0


# ---------- 화면 ----------
def fit(label):
    """안내문 줄바꿈 폭을 실제 칸 폭에 맞춘다 (잘림 방지). label을 돌려준다."""
    label.bind("<Configure>", lambda e: label.config(wraplength=max(e.width - 4, 80)))
    return label


def say(label, text, error=False):
    """안내는 회색, 오류는 빨강"""
    label.config(text=text, foreground=ERROR if error else HINT)


class App:
    def __init__(self, root):
        self.root = root
        root.title("파일 정리")
        # 작은 화면(1366x768 등)에서도 아래쪽 버튼과 결과표가 화면 안에 들어오게
        w = min(1150, root.winfo_screenwidth() - 40)
        h = min(840, root.winfo_screenheight() - 90)
        root.geometry(f"{w}x{h}+{max(0, (root.winfo_screenwidth() - w) // 2)}+0")
        root.minsize(min(w, 860), min(h, 560))
        self.data, notice = load_settings()
        self.sel = None          # 편집 중인 규칙 번호, -1은 새 규칙
        self.dirty = False
        self.loading = False
        self.busy = False
        self.stop, self.stoppable = threading.Event(), False  # 중지 버튼
        self.plan = None         # 미리보기 결과. 설정이 바뀌면 None
        self.hits = {}
        self.q = queue.Queue()

        self.dst = tk.StringVar(value=self.data["dst"])
        self.min_age = tk.StringVar(value=str(self.data["min_age"]))
        self.auto_time = tk.StringVar(value=self.data["auto"]["time"])
        self.f_window = tk.StringVar(value="14")
        self.dirs = tk.BooleanVar(value=self.data["dirs"])
        self.f_name, self.f_ext, self.f_dest = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.f_date = tk.StringVar(value="N")
        self.f_action = tk.StringVar(value="move")
        self.f_word = tk.BooleanVar(value=False)

        self.build()
        self.refresh_sources()
        self.refresh(0)
        self.update_undo()
        self.update_auto_state()
        self.update_banner()
        for v in (self.dst, self.min_age, self.dirs, self.auto_time):
            v.trace_add("write", lambda *_: self.save())
        for v in (self.f_name, self.f_ext, self.f_dest, self.f_date, self.f_action, self.f_word, self.f_window):
            v.trace_add("write", lambda *_: self.on_form_change())
        self.dst.trace_add("write", lambda *_: (self.refresh(self.sel), self.update_example()))
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        if notice:
            root.after(200, lambda: messagebox.showwarning("rules.json", notice))

    def build(self):
        base = tkfont.nametofont("TkDefaultFont")
        self.bold = base.copy()
        self.bold.configure(weight="bold")
        ttk.Style().configure("Accent.TButton", font=self.bold)
        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True)
        self.nb = nb
        page = ttk.Frame(nb)
        nb.add(page, text="정리")
        rpage = ttk.Frame(nb)
        nb.add(rpage, text="규칙")
        ppage = ttk.Frame(nb)
        nb.add(ppage, text="프로젝트")
        cpage = ttk.Frame(nb)
        nb.add(cpage, text="대청소 (한 번에 정리)")

        # ----- 정리: 무엇을 어디로 옮길지 보고 실행 -----
        top = ttk.Frame(page, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="원본 폴더", width=12).grid(row=0, column=0, sticky="nw", pady=2)
        self.src_list = tk.Listbox(top, height=3, activestyle="none")
        self.src_list.grid(row=0, column=1, sticky="we", padx=4, pady=2)
        sb = ttk.Frame(top)
        sb.grid(row=0, column=2, sticky="n")
        ttk.Button(sb, text="추가", command=self.add_source).pack(fill="x")
        ttk.Button(sb, text="빼기", command=self.remove_source).pack(fill="x", pady=2)
        ttk.Label(top, text="대상 기본폴더", width=12).grid(row=1, column=0, sticky="w")
        ttk.Entry(top, textvariable=self.dst).grid(row=1, column=1, sticky="we", padx=4, pady=2)
        ttk.Button(top, text="찾기", command=lambda: self.pick(self.dst)).grid(row=1, column=2)
        top.columnconfigure(1, weight=1)
        ttk.Label(top, text="대상 조건", width=12).grid(row=2, column=0, sticky="w", pady=(4, 0))
        opt = ttk.Frame(top)
        opt.grid(row=2, column=1, sticky="w", padx=4, pady=(4, 0))
        ttk.Spinbox(opt, from_=0, to=365, width=4, textvariable=self.min_age).pack(side="left")
        ttk.Label(opt, text="일 넘게 손대지 않은 파일만 (0이면 전부 · 수정일 기준)").pack(side="left", padx=(4, 16))
        ttk.Checkbutton(opt, text="폴더도 이동", variable=self.dirs).pack(side="left")
        ttk.Label(top, text="자동 정리", width=12).grid(row=3, column=0, sticky="w", pady=(4, 0))
        auto = ttk.Frame(top)
        auto.grid(row=3, column=1, sticky="w", padx=4, pady=(4, 0))
        ttk.Label(auto, text="매일").pack(side="left")
        ttk.Entry(auto, textvariable=self.auto_time, width=6).pack(side="left", padx=4)
        self.b_auto_on = ttk.Button(auto, text="등록", command=self.auto_on)
        self.b_auto_on.pack(side="left")
        self.b_auto_off = ttk.Button(auto, text="해제", command=self.auto_off)
        self.b_auto_off.pack(side="left", padx=4)
        self.auto_state = ttk.Label(auto, foreground=HINT)
        self.auto_state.pack(side="left", padx=4)

        # 지난 자동 정리 결과 (있을 때만 보인다)
        self.banner = tk.Frame(page, padx=10, pady=6)
        self.banner_text = tk.Label(self.banner, justify="left", anchor="w")
        self.banner_text.pack(side="left", fill="x", expand=True)
        self.banner_buttons = ttk.Frame(self.banner)
        self.banner_buttons.pack(side="right")

        bar = ttk.Frame(page, padding=(8, 4))
        bar.pack(fill="x")
        self.bar = bar
        self.b_preview = ttk.Button(bar, text="미리보기", command=self.preview)
        self.b_preview.pack(side="left")
        self.b_run = ttk.Button(bar, text="실행", command=self.run, style="Accent.TButton")
        self.b_run.pack(side="left", padx=(6, 0))
        self.b_stop = ttk.Button(bar, text="중지", command=self.request_stop, state="disabled")
        self.b_stop.pack(side="left", padx=(6, 0))
        self.b_all = ttk.Button(bar, text="모두 선택", command=lambda: self.check_all(True))
        self.b_all.pack(side="left", padx=(24, 0))
        self.b_none = ttk.Button(bar, text="모두 해제", command=lambda: self.check_all(False))
        self.b_none.pack(side="left", padx=4)
        ttk.Button(bar, text="로그 폴더", command=self.open_logs).pack(side="right")
        self.b_undo = ttk.Button(bar, text="실행 되돌리기…", command=self.undo)
        self.b_undo.pack(side="right", padx=4)
        self.status = ttk.Label(page, text="미리보기를 누르면 옮길 파일과 위치가 아래에 나와요.", padding=(8, 2))
        self.status.pack(fill="x")

        fit(ttk.Label(page, text="✓ 칸을 누르거나 줄을 고르고 스페이스를 누르면 실행에서 빼거나 넣을 수 있어요",
                      foreground=HINT, padding=(8, 0, 8, 6))).pack(side="bottom", fill="x")
        res = ttk.Frame(page, padding=(8, 4, 8, 4))
        res.pack(fill="both", expand=True)
        rcols = ("✓", "규칙", "이름", "원본 폴더", "이동 위치", "결과")
        rheads = {"이동 위치": "이동 위치 (대상 기본폴더 기준)"}
        self.result = ttk.Treeview(res, columns=rcols, show="headings")
        for c, w in zip(rcols, (32, 90, 240, 200, 380, 120)):
            self.result.heading(c, text=rheads.get(c, c))
            self.result.column(c, width=w, anchor="center" if c == "✓" else "w", stretch=c != "✓")
        self.result.tag_configure("keep", foreground=MUTED)
        self.result.pack(side="left", fill="both", expand=True)
        rs = ttk.Scrollbar(res, command=self.result.yview)
        rs.pack(side="left", fill="y")
        self.result.configure(yscrollcommand=rs.set)
        self.result.bind("<Button-1>", self.on_result_click)
        self.result.bind("<space>", lambda e: self.toggle(self.result.selection()))

        # ----- 규칙: 목록과 편집 -----
        paned = ttk.PanedWindow(rpage, orient="horizontal")
        paned.pack(fill="both", expand=True, padx=8, pady=8)

        left = ttk.LabelFrame(paned, text="규칙 (프로젝트 → 위에서부터 규칙 → 미분류 순서로 적용)", padding=6)
        cols = ("순위", "규칙명", "조건", "이동 위치", "건수", "상태")
        heads = {"이동 위치": "이동 위치 (대상 기본폴더 기준)"}
        self.tree = ttk.Treeview(left, columns=cols, show="headings", height=12, selectmode="browse")
        for c, w in zip(cols, (40, 100, 180, 230, 45, 140)):
            self.tree.heading(c, text=heads.get(c, c))
            self.tree.column(c, width=w, anchor="center" if c in ("순위", "건수") else "w")
        self.tree.tag_configure("warn", foreground=ERROR)
        self.tree.tag_configure("proj", foreground=HINT)
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        self.tree.bind("<Double-1>", lambda e: self.nb.select(2) if self.tree.identify_row(e.y) == "proj" else None)
        lb = ttk.Frame(left)
        lb.pack(fill="x", pady=(6, 0))
        ttk.Button(lb, text="새 규칙", command=self.new).pack(side="left")
        ttk.Button(lb, text="▲", width=3, command=lambda: self.move(-1)).pack(side="left", padx=(8, 0))
        ttk.Button(lb, text="▼", width=3, command=lambda: self.move(1)).pack(side="left")
        ttk.Button(lb, text="삭제", command=self.delete).pack(side="right")
        ttk.Label(lb, text="건수는 '정리' 탭 미리보기 기준", foreground=HINT).pack(side="right", padx=8)
        paned.add(left, weight=3)

        form = ttk.LabelFrame(paned, text="규칙 편집", padding=8)
        self.form = form
        ttk.Label(form, text="규칙명").grid(row=0, column=0, sticky="w")
        self.e_name = ttk.Entry(form, textvariable=self.f_name)
        self.e_name.grid(row=0, column=1, columnspan=2, sticky="we", pady=2)

        ttk.Label(form, text="동작").grid(row=1, column=0, sticky="w")
        af = ttk.Frame(form)
        af.grid(row=1, column=1, columnspan=2, sticky="w", pady=2)
        ttk.Radiobutton(af, text="이동", value="move", variable=self.f_action).pack(side="left", padx=(0, 10))
        ttk.Radiobutton(af, text="그대로 두기", value="keep", variable=self.f_action).pack(side="left", padx=(0, 10))
        self.r_group = ttk.Radiobutton(af, text="이름+시기로 묶기", value="group", variable=self.f_action)
        self.r_group.pack(side="left")
        self.e_window = ttk.Spinbox(af, from_=1, to=180, width=4, textvariable=self.f_window)
        self.e_window.pack(side="left", padx=(8, 2))
        ttk.Label(af, text="일").pack(side="left")

        ttk.Label(form, text="키워드").grid(row=2, column=0, sticky="nw", pady=2)
        kwf = ttk.Frame(form)
        kwf.grid(row=2, column=1, columnspan=2, sticky="nsew", pady=2)
        self.t_kw = tk.Text(kwf, height=7, width=30, wrap="none", undo=True)
        ks = ttk.Scrollbar(kwf, command=self.t_kw.yview)
        self.t_kw.configure(yscrollcommand=ks.set)
        self.t_kw.pack(side="left", fill="both", expand=True)
        ks.pack(side="left", fill="y")
        self.t_kw.bind("<<Modified>>", self.on_kw_modified)
        fit(ttk.Label(form, text="한 줄에 하나 · 대소문자 무시 · 하나만 들어 있어도 일치",
                      foreground=HINT)).grid(row=3, column=1, columnspan=2, sticky="we")
        self.c_word = ttk.Checkbutton(form, text="영문·숫자는 단어 단위로만 (FW가 fwd에는 안 걸림)", variable=self.f_word)
        self.c_word.grid(row=4, column=1, columnspan=2, sticky="w")

        ttk.Label(form, text="확장자").grid(row=5, column=0, sticky="w", pady=(6, 2))
        self.e_ext = ttk.Entry(form, textvariable=self.f_ext)
        self.e_ext.grid(row=5, column=1, columnspan=2, sticky="we", pady=(6, 2))
        fit(ttk.Label(form, text="예: pdf, xlsx · 비우면 모든 확장자 · 키워드와 함께 쓰면 둘 다 맞아야 함",
                      foreground=HINT)).grid(row=6, column=1, columnspan=2, sticky="we")

        ttk.Label(form, text="이동 위치").grid(row=7, column=0, sticky="w", pady=(6, 2))
        self.e_dest = ttk.Entry(form, textvariable=self.f_dest)
        self.e_dest.grid(row=7, column=1, sticky="we", pady=(6, 2))
        self.b_dest = ttk.Button(form, text="찾기", command=lambda: self.pick(self.f_dest))
        self.b_dest.grid(row=7, column=2, padx=(4, 0))
        self.dest_hint = fit(ttk.Label(form, foreground=HINT))
        self.dest_hint.grid(row=8, column=1, columnspan=2, sticky="we")

        ttk.Label(form, text="날짜 폴더").grid(row=9, column=0, sticky="w", pady=(6, 2))
        df = ttk.Frame(form)
        df.grid(row=9, column=1, columnspan=2, sticky="w", pady=(6, 2))
        self.r_date = []
        for code in ("N", "M", "Y"):
            rb = ttk.Radiobutton(df, text=DATE_LABELS[code], value=code, variable=self.f_date)
            rb.pack(side="left", padx=(0, 10))
            self.r_date.append(rb)
        ttk.Label(form, text="예시").grid(row=10, column=0, sticky="nw")
        self.example = fit(ttk.Label(form, justify="left"))
        self.example.grid(row=10, column=1, columnspan=2, sticky="we")

        fb = ttk.Frame(form)
        fb.grid(row=11, column=0, columnspan=3, sticky="we", pady=(10, 0))
        self.b_apply = ttk.Button(fb, text="적용", command=self.apply)
        self.b_apply.pack(side="right")
        self.b_cancel = ttk.Button(fb, text="취소", command=self.cancel)
        self.b_cancel.pack(side="right", padx=4)
        self.form_msg = fit(ttk.Label(fb, justify="left"))
        self.form_msg.pack(side="left", fill="x", expand=True)
        form.columnconfigure(1, weight=1)
        form.rowconfigure(2, weight=1)
        paned.add(form, weight=2)
        self.projects = ProjectTab(self, ppage)
        self.cleanup = CleanupTab(self, cpage)

    def pick(self, var):
        d = filedialog.askdirectory(initialdir=var.get() or None)
        if d:
            var.set(d.replace("\\", "/"))

    # ---------- 원본 폴더 ----------
    def refresh_sources(self):
        self.src_list.delete(0, "end")
        for s in self.data["sources"]:
            self.src_list.insert("end", s)

    def add_source(self):
        d = filedialog.askdirectory()
        if not d:
            return
        d = d.replace("\\", "/")
        if any(norm(d) == norm(s) for s in self.data["sources"]):
            return
        self.data["sources"].append(d)
        self.refresh_sources()
        self.save()

    def remove_source(self):
        sel = self.src_list.curselection()
        if sel:
            del self.data["sources"][sel[0]]
            self.refresh_sources()
            self.save()

    # ---------- 저장 ----------
    @property
    def rules(self):
        return self.data["rules"]

    def save(self):
        try:
            min_age = max(0, int(self.min_age.get()))
        except ValueError:
            min_age = self.data["min_age"]
        t = self.auto_time.get().strip()
        if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
            self.data["auto"]["time"] = t
        self.data.update(dst=self.dst.get().strip(), min_age=min_age, dirs=self.dirs.get())
        try:
            save_settings(self.data)
        except Exception as e:
            self.status.config(text=f"저장 실패: {e}")
        self.invalidate()
        self.refresh_projects_row()  # 프로젝트 탭에서 바꾼 내용도 규칙 목록 맨 위에 반영

    def invalidate(self):
        """설정이 바뀌면 미리보기와 건수는 더 이상 맞지 않는다."""
        if hasattr(self, "cleanup"):
            self.cleanup.invalidate()
        if self.plan is not None:
            self.plan = None
            self.b_run.config(text="실행")
            self.status.config(text="설정이 바뀌었어요. 미리보기를 다시 해 주세요.")
        if self.hits:
            self.hits = {}
            for iid in self.tree.get_children():
                self.tree.set(iid, "건수", "")

    # ---------- 규칙 목록 ----------
    def summary(self, r):
        if r["name"] == FALLBACK:
            cond = "(다른 규칙에 안 맞는 전부)"
        else:
            kws = r["keywords"]
            cond = ", ".join(kws[:3]) + (f" 외 {len(kws) - 3}개" if len(kws) > 3 else "")
            if r["exts"]:
                cond = (cond + " · " if cond else "") + "." + ", .".join(r["exts"])
            if r["word"] and kws:
                cond = "[단어] " + cond
        if r["action"] == "keep":
            where = "(그대로 두기)"
        elif r["action"] == "group":
            dst = self.dst.get().strip()
            where = "tasks" + f"  [이름+시기로 묶기 · {r['window']}일]"
        else:
            dst = self.dst.get().strip()
            where = self.short_dest(rule_base(r, dst)) if (os.path.isabs(r["dest"]) or dst) else "(대상 기본폴더 없음)"
            if r["date"] != "N":
                where += f"  [{DATE_LABELS[r['date']]}]"
        return cond, where

    def refresh(self, select=None):
        self.tree.delete(*self.tree.get_children())
        self.tree.insert("", "end", iid="proj", tags=("proj",))
        self.refresh_projects_row()
        self.shadow = shadowed(self.rules)
        for i, r in enumerate(self.rules):
            cond, where = self.summary(r)
            state = f"⚠ '{self.shadow[i]}'에 가려짐" if i in self.shadow else ""
            hits = self.hits.get(r["name"], 0 if self.hits else "")
            self.tree.insert("", "end", iid=str(i), values=(i + 1, r["name"], cond, where, hits, state),
                             tags=("warn",) if state else ())
        if select is not None and 0 <= select < len(self.rules):
            if self.sel != select:
                self.sel = None
            self.tree.selection_set(str(select))
            self.tree.see(str(select))
            if self.sel is None:
                self.load_form(select)

    def refresh_projects_row(self):
        """규칙 목록 맨 위: 규칙보다 먼저 보는 진행 중 프로젝트 (편집은 프로젝트 탭)"""
        if not self.tree.exists("proj"):
            return
        active = [p for p in self.data["projects"] if p["status"] == "active"]
        names = ", ".join(p["name"] for p in active[:3]) + (f" 외 {len(active) - 3}개" if len(active) > 3 else "")
        hits = sum(self.hits.get(p["name"], 0) for p in active) if self.hits else ""
        self.tree.item("proj", values=("—", f"프로젝트 {len(active)}개", names or "(없음 · 더블클릭해 등록)",
                                       "project/이름", hits, "프로젝트 탭에서 편집"))

    def selected(self):
        sel = self.tree.selection()
        return int(sel[0]) if sel and sel[0] != "proj" else None

    def on_select(self, _):
        if self.tree.selection() == ("proj",):
            self.tree.selection_remove("proj")
            return
        i = self.selected()
        if i is None or i == self.sel:
            return
        if not self.confirm_leave():
            if self.sel is not None and self.sel >= 0:
                self.tree.selection_set(str(self.sel))
            else:
                self.tree.selection_remove(self.tree.selection())
            return
        self.tree.selection_set(str(i))  # 적용하면서 목록을 다시 그렸을 수 있다
        self.load_form(i)

    # ---------- 편집 칸 ----------
    def load_form(self, i):
        self.loading = True
        r = self.rules[i] if i >= 0 else new_rule()
        self.sel = i
        fb = r["name"] == FALLBACK
        self.form.config(text="새 규칙" if i < 0 else f"규칙 편집 — {r['name']}")
        self.f_name.set(r["name"])
        self.e_name.config(state="disabled" if fb else "normal")
        self.t_kw.config(state="normal")
        self.t_kw.delete("1.0", "end")
        self.t_kw.insert("1.0", "\n".join(r["keywords"]))
        self.t_kw.edit_reset()
        self.t_kw.edit_modified(False)
        self.t_kw.config(state="disabled" if fb else "normal", background="#eeeeee" if fb else "white")
        self.f_ext.set(", ".join(r["exts"]))
        self.e_ext.config(state="disabled" if fb else "normal")
        self.f_word.set(r["word"])
        self.c_word.config(state="disabled" if fb else "normal")
        self.f_dest.set(r["dest"])
        self.f_date.set(r["date"])
        self.f_action.set(r["action"])
        self.f_window.set(str(r.get("window", 14)))
        self.r_group.config(state="normal" if fb else "disabled")
        self.loading = False
        self.set_dirty(False)
        if i in getattr(self, "shadow", {}):
            say(self.form_msg, f"위의 '{self.shadow[i]}' 규칙이 이 규칙에 맞는 파일을 모두 먼저 가져가요. 순서나 조건을 확인해 주세요.", True)
        else:
            say(self.form_msg, "미분류는 동작, 이동 위치, 날짜 폴더만 바꿀 수 있어요." if fb else "")
        self.update_example()

    def on_kw_modified(self, _):
        if self.t_kw.edit_modified():
            self.t_kw.edit_modified(False)
            self.on_form_change()

    def on_form_change(self):
        if self.loading:
            return
        self.set_dirty(True)
        self.update_example()

    def set_dirty(self, d):
        self.dirty = d and self.sel is not None
        state = "normal" if self.dirty or self.sel == -1 else "disabled"
        self.b_apply.config(state=state)
        self.b_cancel.config(state=state)

    def form_rule(self):
        return new_rule(self.f_name.get().strip(),
                        keyword_list(self.t_kw.get("1.0", "end").splitlines()),
                        ext_list(self.f_ext.get()),
                        self.f_dest.get().strip().replace("\\", "/"),
                        self.f_date.get() or "N",
                        self.f_action.get() or "move",
                        self.f_word.get(),
                        self.window_value())

    def window_value(self):
        try:
            return max(1, int(self.f_window.get()))
        except ValueError:
            return 14

    def update_example(self):
        r = self.form_rule()
        keep = r["action"] == "keep"
        group = r["action"] == "group"
        state = "disabled" if keep or group else "normal"
        for w in [self.e_dest, self.b_dest] + self.r_date:
            w.config(state=state)
        self.e_window.config(state="normal" if group else "disabled")
        dst = self.dst.get().strip()
        name = r["name"] or "규칙명"
        self.dest_hint.config(text=(f"비우면 {os.path.join(dst, name)}" if dst else "비우면 대상 기본폴더/규칙명")
                              + " · 상대경로는 대상 기본폴더 아래")
        if keep:
            self.example.config(text="맞는 파일은 원본 폴더에 그대로 둬요. (아래 규칙으로도 넘어가지 않음)")
        elif group:
            base = os.path.join(dst or "대상 기본폴더", "tasks", f"{datetime.date.today():%Y-%m}")
            self.example.config(text=f"{os.path.join(base, '묶음이름', '파일명.pdf')}\n"
                                     f"이름이 비슷하고 {r['window']}일 안에 만든 파일끼리 묶고, 혼자면 {base}에 바로 넣어요.")
        elif not os.path.isabs(r["dest"]) and not dst:
            self.example.config(text="대상 기본폴더를 먼저 지정하세요.")
        else:
            r["name"] = name
            self.example.config(text=os.path.join(target_folder(r, dst, datetime.datetime.now()), "파일명.pdf"))

    def rule_error(self, r, i):
        fb = i >= 0 and self.rules[i]["name"] == FALLBACK
        if fb:
            r.update(name=FALLBACK, keywords=[], exts=[], word=False)
        else:
            err = name_error(r["name"])
            if err:
                return err
            if r["name"] == FALLBACK or any(j != i and x["name"] == r["name"] for j, x in enumerate(self.rules)):
                return "같은 이름의 규칙이 있어요."
            if not r["keywords"] and not r["exts"]:
                return "키워드나 확장자 중 하나는 입력해 주세요."
        if r["action"] == "group" and not fb:
            return "이름+시기로 묶기는 미분류에서만 쓸 수 있어요."
        if r["action"] == "move":
            return dest_error(r["dest"])
        return None

    def apply(self):
        if self.sel is None:
            return False
        r = self.form_rule()
        err = self.rule_error(r, self.sel)
        if err:
            say(self.form_msg, err, True)
            return False
        if self.sel < 0:
            i = len(self.rules) - 1
            self.rules.insert(i, r)
        else:
            i = self.sel
            self.rules[i] = r
        self.save()
        self.sel = i
        self.set_dirty(False)
        self.refresh(i)
        self.load_form(i)
        if not self.form_msg.cget("text"):
            say(self.form_msg, "적용했어요.")
        return True

    def cancel(self):
        if self.sel is None:
            return
        if self.sel < 0:
            self.sel = None
            self.refresh(0)
        else:
            self.load_form(self.sel)

    def confirm_leave(self):
        """편집 중인 내용이 있으면 물어본다. 계속 진행해도 되면 True."""
        if not self.dirty:
            return True
        name = self.f_name.get().strip() or "새 규칙"
        ans = messagebox.askyesnocancel("변경 내용", f"'{name}' 규칙의 변경 내용을 적용할까요?")
        if ans is None:
            return False
        if ans:
            return self.apply()
        self.set_dirty(False)
        return True

    def new(self):
        if not self.confirm_leave():
            return
        self.tree.selection_remove(self.tree.selection())
        self.load_form(-1)
        self.set_dirty(False)
        self.e_name.focus_set()

    def delete(self):
        i = self.selected()
        if i is None:
            return
        if self.rules[i]["name"] == FALLBACK:
            messagebox.showinfo("안내", "미분류 규칙은 지울 수 없어요.")
            return
        if messagebox.askyesno("삭제", f"'{self.rules[i]['name']}' 규칙을 지울까요?"):
            del self.rules[i]
            self.save()
            self.sel = None
            self.dirty = False
            self.refresh(min(i, len(self.rules) - 1))

    def move(self, d):
        i = self.selected()
        if i is None:
            return
        j = i + d
        if j < 0 or j >= len(self.rules) or FALLBACK in (self.rules[i]["name"], self.rules[j]["name"]):
            return
        self.rules[i], self.rules[j] = self.rules[j], self.rules[i]
        self.save()
        if self.sel == i:
            self.sel = j
        self.refresh(j)
        if self.sel == j and not self.dirty:
            self.load_form(j)  # 가려짐 안내를 새 순서에 맞춘다

    # ---------- 미리보기 ----------
    def short_dest(self, path):
        """대상 기본폴더 안이면 그 아래 경로만. 공통 앞부분을 빼야 끝부분이 보인다."""
        dst = self.dst.get().strip()
        if dst and path and inside(path, dst):
            rel = os.path.relpath(path, dst).replace("\\", "/")
            return "(대상 기본폴더)" if rel == "." else rel
        return path

    def short_src(self, folder):
        """원본 폴더 안이면 '바탕화면/하위'처럼 원본 폴더 이름부터"""
        for s in self.data["sources"]:
            if inside(folder, s):
                rel = os.path.relpath(folder, s).replace("\\", "/")
                name = os.path.basename(s.rstrip("/\\")) or s
                return name if rel == "." else f"{name}/{rel}"
        return folder

    def plan_row(self, it):
        mark = NOCHECK if it["keep"] else (CHECK if it["checked"] else UNCHECK)
        return (mark, it["rule"], os.path.basename(it["path"]), self.short_src(os.path.dirname(it["path"])),
                self.short_dest(it["folder"]) or "(그대로 둠)", "그대로 둠" if it["keep"] else ("예정" if it["checked"] else "제외"))

    def preview(self):
        if self.busy or not self.confirm_leave():
            return False
        self.save()
        err = check_settings(self.data)
        if err:
            messagebox.showwarning("확인", err)
            return False
        plan, problems = make_plan(self.data)
        if problems:
            messagebox.showwarning("읽지 못한 항목", "\n".join(problems[:20]))
        for it in plan:
            it["checked"] = not it["keep"]
        self.plan = plan
        self.hits = {}
        for it in plan:
            self.hits[it["hit"]] = self.hits.get(it["hit"], 0) + 1
        self.refresh(self.sel if self.sel is not None and self.sel >= 0 else None)
        self.result.delete(*self.result.get_children())
        for i, it in enumerate(plan):
            self.result.insert("", "end", iid=str(i), values=self.plan_row(it), tags=("keep",) if it["keep"] else ())
        self.update_count()
        return True

    def update_count(self):
        moves = sum(1 for it in self.plan if it["checked"])
        keeps = sum(1 for it in self.plan if it["keep"])
        excluded = len(self.plan) - moves - keeps
        text = f"이동 예정 {moves}개"
        if excluded:
            text += f" · 제외 {excluded}개"
        if keeps:
            text += f" · 그대로 둠 {keeps}개"
        self.status.config(text=text)
        self.b_run.config(text=f"실행 ({moves}개)")

    def toggle(self, iids):
        if self.busy or self.plan is None:
            return
        for iid in iids:
            it = self.plan[int(iid)]
            if not it["keep"]:
                it["checked"] = not it["checked"]
                self.result.item(iid, values=self.plan_row(it))
        self.update_count()

    def check_all(self, on):
        if self.busy or self.plan is None:
            return
        for i, it in enumerate(self.plan):
            if not it["keep"]:
                it["checked"] = on
                self.result.item(str(i), values=self.plan_row(it))
        self.update_count()

    def on_result_click(self, e):
        if self.result.identify_region(e.x, e.y) == "cell" and self.result.identify_column(e.x) == "#1":
            iid = self.result.identify_row(e.y)
            if iid:
                self.toggle([iid])
                return "break"

    # ---------- 실행 / 되돌리기 ----------
    def run(self):
        if self.busy:
            return
        if not self.confirm_leave():
            return
        if self.plan is None:
            if self.preview():
                self.status.config(text=self.status.cget("text") + " · 확인한 뒤 실행을 다시 눌러 주세요")
            return
        todo = [(it["rule"], it["path"], it["folder"]) for it in self.plan if it["checked"]]
        if not todo:
            messagebox.showinfo("실행", "옮길 항목이 없어요.")
            return
        if not messagebox.askyesno("실행", f"{len(todo)}개를 실제로 옮길까요?"):
            return
        self.start(lambda report: execute(todo, report, stop=self.stop), len(todo), "옮기는 중", stoppable=True)

    def undo(self, sink=None):
        """실행 기록을 골라 되돌린다. 기록이 하나면 바로 확인창."""
        if self.busy:
            return
        runs = run_list()
        if not runs:
            messagebox.showinfo("되돌리기", "되돌릴 실행 기록이 없어요.")
            return
        run = runs[0] if len(runs) == 1 else self.pick_run(runs)
        if run:
            self.undo_run(run[0], sink, newest=run is runs[0])

    def pick_run(self, runs):
        """되돌릴 실행 고르기 창. 고른 (경로, 종류, 시각, 개수) 또는 None"""
        top = tk.Toplevel(self.root)
        top.title("되돌릴 실행 고르기")
        top.transient(self.root)
        ttk.Label(top, text="아직 되돌리지 않은 실행이에요. 하나를 골라 되돌리세요.", padding=(10, 10, 10, 4)).pack(anchor="w")
        tv = ttk.Treeview(top, columns=("종류", "시각", "개수"), show="headings", height=min(len(runs), 10), selectmode="browse")
        for c, w in (("종류", 100), ("시각", 150), ("개수", 80)):
            tv.heading(c, text=c)
            tv.column(c, width=w, anchor="w" if c == "종류" else "center")
        for i, (_, kind, when, count) in enumerate(runs):
            tv.insert("", "end", iid=str(i), values=(kind, when, f"{count}개"))
        tv.pack(fill="both", expand=True, padx=10)
        choice = []

        def ok(_=None):
            sel = tv.selection()
            if sel:
                choice.append(runs[int(sel[0])])
                top.destroy()

        bf = ttk.Frame(top, padding=10)
        bf.pack(fill="x")
        ttk.Button(bf, text="되돌리기", command=ok, style="Accent.TButton").pack(side="right")
        ttk.Button(bf, text="취소", command=top.destroy).pack(side="right", padx=4)
        tv.bind("<Double-1>", ok)
        top.bind("<Return>", ok)
        top.bind("<Escape>", lambda e: top.destroy())
        tv.selection_set("0")
        tv.focus("0")
        tv.focus_set()
        top.grab_set()
        self.root.wait_window(top)
        return choice[0] if choice else None

    def undo_run(self, path, sink=None, newest=True):
        try:
            items = read_run(path)
        except Exception as e:
            messagebox.showerror("되돌리기", f"실행 기록을 읽지 못했어요.\n{e}")
            return
        kind, when = run_info(path)
        text = f"{kind} · {when} 실행에서 옮긴 {len(items)}개를 원래 자리로 돌려놓을까요?"
        if not newest:
            text += "\n\n그 뒤에 한 실행이 있어요. 그 사이 다시 옮겨진 파일이나 원래 자리에 같은 이름이 생긴 파일은 건너뛰어요."
        if not messagebox.askyesno("되돌리기", text):
            return
        self.start(lambda report: undo(path, report), len(items), "되돌리는 중", sink)

    # ---------- 지난 자동 정리 알림 ----------
    def update_banner(self):
        for w in self.banner_buttons.winfo_children():
            w.destroy()
        info = read_auto_last()
        if not info or info.get("seen") or not (info.get("moved") or info.get("failed") or info.get("error")):
            self.banner.pack_forget()
            return
        run = os.path.join(run_dir(), info["run"]) if info.get("run") else ""
        if info.get("error"):
            text = f"자동 정리가 {info['time']}에 멈췄어요: {info['error']}"
            bg, fg = "#FDECEA", "#8C1D18"
        else:
            text = f"자동 정리 {info['time']} · {info['moved']}개 옮김"
            if info.get("failed"):
                text += f" · 실패 {info['failed']}개"
            if info.get("problems"):
                text += f" · 읽지 못한 항목 {info['problems']}개"
            if run and not os.path.exists(run):
                text += " · 되돌림"
            bg, fg = ("#FFF4E5", "#663C00") if info.get("failed") else ("#E8F0FE", "#174EA6")
        self.banner.config(bg=bg)
        self.banner_text.config(text=text, bg=bg, fg=fg)
        buttons = []
        if run and os.path.exists(run):
            buttons += [("옮긴 파일 보기", lambda: self.show_run(run)), ("되돌리기", lambda: self.undo_run(run, newest=run == last_run()))]
        if info.get("failed") or info.get("error") or info.get("problems"):
            buttons.append(("로그 폴더", self.open_logs))
        buttons.append(("확인", self.dismiss_banner))
        for text, cmd in buttons:
            ttk.Button(self.banner_buttons, text=text, command=cmd).pack(side="left", padx=(4, 0))
        self.banner.pack(fill="x", padx=8, pady=(0, 4), before=self.bar)

    def show_run(self, path):
        """실행 기록에 남은 이동 내역을 결과표에 보여준다."""
        if self.busy:
            return
        try:
            items = read_run(path)
        except Exception as e:
            messagebox.showerror("실행 기록", f"실행 기록을 읽지 못했어요.\n{e}")
            return
        kind, when = run_info(path)
        self.invalidate()
        self.result.delete(*self.result.get_children())
        for it in items:
            self.result.insert("", "end", values=("", kind, os.path.basename(it["src"]), self.short_src(os.path.dirname(it["src"])),
                                                  self.short_dest(it["dest"]), "옮김"))
        self.status.config(text=f"{kind} {when}에 옮긴 {len(items)}개 · 미리보기를 누르면 다시 계획을 보여줘요")

    def dismiss_banner(self):
        info = read_auto_last()
        if info:
            info["seen"] = True
            try:
                with open(auto_last_path(), "w", encoding="utf-8") as f:
                    json.dump(info, f, ensure_ascii=False)
            except OSError:
                pass
        self.update_banner()

    # 실행 결과를 보여줄 곳 (sink): begin, add_row, set_status, finished
    def begin(self):
        self.result.delete(*self.result.get_children())

    def add_row(self, row):
        rule, path, dest, state = row
        self.result.insert("", "end", values=("", rule, os.path.basename(path), self.short_src(os.path.dirname(path)),
                                              self.short_dest(dest), state))
        self.result.see(self.result.get_children()[-1])

    def set_status(self, text):
        self.status.config(text=text)

    def finished(self):
        pass

    def request_stop(self):
        """지금 하는 분석이나 옮기기를 멈춘다. 이미 옮긴 파일은 실행 기록에 남아 되돌릴 수 있다."""
        if self.busy and self.stoppable:
            self.stop.set()
            for b in (self.b_stop, self.cleanup.b_stop):
                b.config(state="disabled")

    def start(self, job, total, label, sink=None, stoppable=False):
        self.invalidate()
        self.stop = threading.Event()
        self.set_busy(True, stoppable)
        self.sink = sink or self
        self.sink.begin()
        self.total, self.label, self.count = total, label, 0
        self.sink.set_status(f"{label}... 0 / {total}")

        def work():
            try:
                results, log, log_err = job(lambda row: self.q.put(("row", row)))
                self.q.put(("done", results, log, log_err))
            except Exception as e:
                self.q.put(("error", str(e)))

        threading.Thread(target=work, daemon=True).start()
        self.root.after(100, self.poll)

    def poll(self):
        try:
            while True:
                msg = self.q.get_nowait()
                if msg[0] == "row":
                    self.count += 1
                    self.sink.add_row(msg[1])
                    self.sink.set_status(f"{self.label}... {self.count} / {self.total}")
                elif msg[0] == "done":
                    _, results, log, log_err = msg
                    ok = sum(1 for r in results if r[3] in ("완료", "되돌림"))
                    if not log:
                        text = log_err
                    elif self.stop.is_set() and len(results) < self.total:
                        text = f"중지했어요 · 옮긴 {ok}개 / 예정 {self.total}개" + (" (되돌리기로 돌려놓을 수 있어요)" if ok else "")
                        text += f" · 로그 기록 실패: {log_err}" if log_err else f" · 로그 {log}"
                    else:
                        text = f"완료 {ok} / 전체 {len(results)}"
                        text += f" · 로그 기록 실패: {log_err}" if log_err else f" · 로그 {log}"
                    self.sink.set_status(text)
                    self.set_busy(False)
                    self.sink.finished()
                    self.update_banner()
                    return
                else:
                    self.sink.set_status(f"오류로 멈췄어요: {msg[1]}")
                    self.set_busy(False)
                    return
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def set_busy(self, b, stoppable=False):
        self.busy = b
        self.stoppable = b and stoppable
        for w in (self.b_preview, self.b_run, self.b_all, self.b_none):
            w.config(state="disabled" if b else "normal")
        for w in (self.b_stop, self.cleanup.b_stop):
            w.config(state="normal" if self.stoppable else "disabled")
        self.cleanup.set_busy(b)
        self.update_undo()

    def update_undo(self):
        state = "normal" if not self.busy and last_run() else "disabled"
        self.b_undo.config(state=state)
        self.cleanup.b_undo.config(state=state)

    # ---------- 자동 정리 등록 ----------
    def update_auto_state(self):
        if not sys.platform.startswith("win"):
            self.auto_state.config(text="(Windows에서만 쓸 수 있어요)")
            for w in (self.b_auto_on, self.b_auto_off):
                w.config(state="disabled")
            return
        ok, _ = schtasks("/Query", "/TN", TASK_NAME)
        info = read_auto_last()
        last = f" · 마지막 실행 {info['time']}" if info else " · 아직 실행 전"
        self.auto_state.config(text="등록됨" + last if ok else "등록 안 됨")

    def auto_on(self):
        self.save()
        t = self.auto_time.get().strip()
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
            messagebox.showwarning("자동 정리", "시각은 12:30처럼 적어 주세요.")
            return
        err = check_settings(self.data)
        if err:
            messagebox.showwarning("자동 정리", err)
            return
        if self.data["min_age"] == 0 and not messagebox.askyesno(
                "자동 정리", "'며칠 넘게 손대지 않은 파일만'이 0이라 작업 중인 파일도 옮겨져요. 그래도 등록할까요?"):
            return
        ok, out = schtasks(*schedule_args(t))
        if ok:
            messagebox.showinfo("자동 정리", f"매일 {t}에 자동으로 정리해요.\nPC가 꺼져 있던 날은 건너뛰어요.")
        else:
            messagebox.showerror("자동 정리", f"작업 스케줄러에 등록하지 못했어요.\n{out}")
        self.update_auto_state()

    def auto_off(self):
        ok, out = schtasks("/Delete", "/F", "/TN", TASK_NAME)
        if not ok:
            messagebox.showerror("자동 정리", f"해제하지 못했어요.\n{out}")
        self.update_auto_state()

    def open_logs(self):
        os.makedirs(LOGDIR, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(LOGDIR)
        else:
            os.system(f'{"open" if sys.platform == "darwin" else "xdg-open"} "{LOGDIR}"')

    def on_close(self):
        if self.busy and not messagebox.askyesno("닫기", "아직 작업 중이에요. 그래도 닫을까요?"):
            return
        if not self.confirm_leave():
            return
        self.root.destroy()


def tree_stats(folder):
    """(파일 수, 마지막 수정일 또는 None)"""
    n, last = 0, None
    for p in walk_files(folder):
        n += 1
        try:
            t = os.path.getmtime(p)
        except OSError:
            continue
        last = t if last is None else max(last, t)
    return n, (datetime.datetime.fromtimestamp(last) if last else None)


class ProjectTab:
    """프로젝트 등록·수정·삭제, 진행 중/완료. 진행 중인 프로젝트 파일은 대상 기본폴더/project/이름으로 모인다."""

    def __init__(self, app, parent):
        self.app = app
        self.sel = None   # 편집 중인 번호, -1은 새 프로젝트
        self.dirty = False
        self.loading = False
        self.f_name = tk.StringVar()
        self.f_word = tk.BooleanVar(value=False)
        self.build(parent)
        for v in (self.f_name, self.f_word):
            v.trace_add("write", lambda *_: self.on_change())
        self.refresh()
        self.load(0 if self.projects else -1)

    @property
    def projects(self):
        return self.app.data["projects"]

    def build(self, page):
        fit(ttk.Label(page, foreground=HINT, padding=(8, 8, 8, 0), justify="left", text=(
            "진행 중인 프로젝트는 정리할 때 규칙보다 먼저 봐요. 키워드가 들어간 파일은 대상 기본폴더/project/이름 으로 모여요.\n"
            "완료하면 폴더를 archive/project/이름 으로 옮기고, 그 뒤로는 파일을 모으지 않아요. "
            "대청소에서는 완료한 프로젝트도 봐서 지난 파일을 archive로 보내요."))).pack(fill="x")
        paned = ttk.PanedWindow(page, orient="horizontal")
        paned.pack(fill="both", expand=True, padx=8, pady=8)

        left = ttk.LabelFrame(paned, text="프로젝트", padding=6)
        cols = ("이름", "상태", "키워드", "파일 수", "마지막 파일", "위치")
        self.tree = ttk.Treeview(left, columns=cols, show="headings", selectmode="browse")
        for c, w in zip(cols, (140, 60, 200, 60, 90, 260)):
            self.tree.heading(c, text=c)
            self.tree.column(c, width=w, anchor="center" if c in ("상태", "파일 수", "마지막 파일") else "w")
        self.tree.tag_configure("done", foreground=MUTED)
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        lb = ttk.Frame(left)
        lb.pack(fill="x", pady=(6, 0))
        ttk.Button(lb, text="새 프로젝트", command=self.new).pack(side="left")
        self.b_done = ttk.Button(lb, text="완료 처리", command=self.complete)
        self.b_done.pack(side="left", padx=(8, 0))
        self.b_reopen = ttk.Button(lb, text="다시 진행", command=self.reopen)
        self.b_reopen.pack(side="left", padx=4)
        ttk.Button(lb, text="폴더 열기", command=self.open_folder).pack(side="left")
        ttk.Button(lb, text="새로 고침", command=self.refresh).pack(side="left", padx=4)
        ttk.Button(lb, text="삭제", command=self.delete).pack(side="right")
        paned.add(left, weight=3)

        form = ttk.LabelFrame(paned, text="프로젝트 편집", padding=8)
        self.form = form
        ttk.Label(form, text="이름").grid(row=0, column=0, sticky="w")
        ttk.Entry(form, textvariable=self.f_name).grid(row=0, column=1, sticky="we", pady=2)
        ttk.Label(form, text="키워드").grid(row=1, column=0, sticky="nw", pady=2)
        kwf = ttk.Frame(form)
        kwf.grid(row=1, column=1, sticky="nsew", pady=2)
        self.t_kw = tk.Text(kwf, height=8, width=30, wrap="none", undo=True)
        ks = ttk.Scrollbar(kwf, command=self.t_kw.yview)
        self.t_kw.configure(yscrollcommand=ks.set)
        self.t_kw.pack(side="left", fill="both", expand=True)
        ks.pack(side="left", fill="y")
        self.t_kw.bind("<<Modified>>", self.on_kw_modified)
        fit(ttk.Label(form, foreground=HINT, justify="left", text="한 줄에 하나 · 파일명에 하나만 들어 있어도 이 프로젝트로 모아요\n"
                      "예: 업그레이드, upgrade, 장비명, 고객사명")).grid(row=2, column=1, sticky="we")
        ttk.Checkbutton(form, text="영문·숫자는 단어 단위로만", variable=self.f_word).grid(row=3, column=1, sticky="w", pady=(4, 0))
        self.where = fit(ttk.Label(form, foreground=HINT, justify="left"))
        self.where.grid(row=4, column=1, sticky="we", pady=(6, 0))
        fb = ttk.Frame(form)
        fb.grid(row=5, column=0, columnspan=2, sticky="we", pady=(10, 0))
        self.b_apply = ttk.Button(fb, text="적용", command=self.apply)
        self.b_apply.pack(side="right")
        self.b_cancel = ttk.Button(fb, text="취소", command=self.cancel)
        self.b_cancel.pack(side="right", padx=4)
        self.msg = fit(ttk.Label(fb, justify="left"))
        self.msg.pack(side="left", fill="x", expand=True)
        form.columnconfigure(1, weight=1)
        form.rowconfigure(1, weight=1)
        paned.add(form, weight=2)

    # ---------- 목록 ----------
    def folder(self, p):
        dst = self.app.dst.get().strip()
        return os.path.join(dst, project_dest(p)) if dst else ""

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        for i, p in enumerate(self.projects):
            folder = self.folder(p)
            n, last = tree_stats(folder) if folder and os.path.isdir(folder) else (0, None)
            kws = ", ".join(p["keywords"][:4]) + (f" 외 {len(p['keywords']) - 4}개" if len(p["keywords"]) > 4 else "")
            self.tree.insert("", "end", iid=str(i), tags=("done",) if p["status"] == "done" else (), values=(
                p["name"], "진행 중" if p["status"] == "active" else "완료", kws, n,
                f"{last:%Y-%m-%d}" if last else "-", self.app.short_dest(folder) or "(대상 기본폴더 없음)"))
        if self.sel is not None and 0 <= self.sel < len(self.projects):
            self.tree.selection_set(str(self.sel))
        self.update_buttons()

    def update_buttons(self):
        p = self.projects[self.sel] if self.sel is not None and self.sel >= 0 else None
        self.b_done.config(state="normal" if p and p["status"] == "active" else "disabled")
        self.b_reopen.config(state="normal" if p and p["status"] == "done" else "disabled")

    def on_select(self, _):
        sel = self.tree.selection()
        if not sel:
            return
        i = int(sel[0])
        if i == self.sel:
            return
        if not self.confirm_leave():
            if self.sel is not None and self.sel >= 0:
                self.tree.selection_set(str(self.sel))
            else:
                self.tree.selection_remove(self.tree.selection())
            return
        self.tree.selection_set(str(i))
        self.load(i)

    # ---------- 편집 ----------
    def load(self, i):
        self.loading = True
        p = self.projects[i] if i >= 0 else new_project()
        self.sel = i
        self.form.config(text="새 프로젝트" if i < 0 else f"프로젝트 편집 — {p['name']}")
        self.f_name.set(p["name"])
        self.t_kw.delete("1.0", "end")
        self.t_kw.insert("1.0", "\n".join(p["keywords"]))
        self.t_kw.edit_reset()
        self.t_kw.edit_modified(False)
        self.f_word.set(p["word"])
        self.loading = False
        self.set_dirty(False)
        say(self.msg, "")
        if i >= 0:
            extra = f" · 완료 {p['done']}" if p["status"] == "done" else ""
            self.where.config(text=f"위치: {self.folder(p) or '(대상 기본폴더를 먼저 지정하세요)'}\n등록 {p['created']}{extra}")
        else:
            self.where.config(text="적용하면 진행 중인 프로젝트로 등록돼요.")
        self.update_buttons()

    def on_kw_modified(self, _):
        if self.t_kw.edit_modified():
            self.t_kw.edit_modified(False)
            self.on_change()

    def on_change(self):
        if not self.loading:
            self.set_dirty(True)

    def set_dirty(self, d):
        self.dirty = d and self.sel is not None
        state = "normal" if self.dirty or self.sel == -1 else "disabled"
        self.b_apply.config(state=state)
        self.b_cancel.config(state=state)

    def confirm_leave(self):
        if not self.dirty:
            return True
        name = self.f_name.get().strip() or "새 프로젝트"
        ans = messagebox.askyesnocancel("변경 내용", f"'{name}' 프로젝트의 변경 내용을 적용할까요?")
        if ans is None:
            return False
        if ans:
            return self.apply()
        self.set_dirty(False)
        return True

    def apply(self):
        if self.sel is None:
            return False
        name = self.f_name.get().strip()
        kws = keyword_list(self.t_kw.get("1.0", "end").splitlines())
        err = name_error(name)
        if err:
            say(self.msg, err.replace("규칙명", "프로젝트 이름"), True)
            return False
        if any(j != self.sel and p["name"].lower() == name.lower() for j, p in enumerate(self.projects)):
            say(self.msg, "같은 이름의 프로젝트가 있어요.", True)
            return False
        if not kws:
            say(self.msg, "키워드를 하나 이상 입력해 주세요.", True)
            return False
        if self.sel < 0:
            self.projects.append(new_project(name, kws, self.f_word.get()))
            i = len(self.projects) - 1
        else:
            i = self.sel
            p = self.projects[i]
            if p["name"] != name and not self.move_folder(p, dict(p, name=name)):
                return False
            p.update(name=name, keywords=kws, word=self.f_word.get())
        self.app.save()
        self.sel = i
        self.refresh()
        self.load(i)
        say(self.msg, "적용했어요.")
        return True

    def cancel(self):
        if self.sel is not None:
            self.load(self.sel if self.sel >= 0 else (0 if self.projects else -1))

    def new(self):
        if not self.confirm_leave():
            return
        self.tree.selection_remove(self.tree.selection())
        self.load(-1)

    def delete(self):
        if self.sel is None or self.sel < 0:
            return
        p = self.projects[self.sel]
        if not messagebox.askyesno("삭제", f"'{p['name']}' 프로젝트 등록을 지울까요?\n폴더와 파일은 그대로 남아요."):
            return
        del self.projects[self.sel]
        self.app.save()
        self.sel = None
        self.dirty = False
        self.refresh()
        self.load(0 if self.projects else -1)

    # ---------- 완료 / 다시 진행 ----------
    def move_folder(self, old, new):
        """프로젝트 폴더를 옮긴다 (완료, 다시 진행, 이름 바꾸기). 성공하면 True"""
        if self.app.busy:
            messagebox.showinfo("프로젝트", "정리 작업이 끝난 뒤 다시 해 주세요.")
            return False
        src, dst = self.folder(old), self.folder(new)
        if not src or not os.path.isdir(src):
            return True  # 아직 폴더가 없으면 옮길 것도 없다
        if os.path.exists(dst):
            messagebox.showwarning("프로젝트", f"옮길 자리에 이미 폴더가 있어요:\n{dst}")
            return False
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.move(src, dst)
        except Exception as e:
            messagebox.showerror("프로젝트", f"폴더를 옮기지 못했어요.\n{e}")
            return False
        log = Log("프로젝트 폴더 이동")
        log.write(f"{old['name']}\t{src}\t{dst}")
        log.close()
        return True

    def set_status(self, status):
        if self.sel is None or self.sel < 0 or not self.confirm_leave():
            return
        p = self.projects[self.sel]
        new = dict(p, status=status)
        verb = "완료 처리" if status == "done" else "다시 진행"
        if not messagebox.askyesno("프로젝트", f"'{p['name']}'을 {verb}할까요?\n폴더: {self.folder(p) or '-'}\n→ {self.folder(new) or '-'}"):
            return
        if not self.move_folder(p, new):
            return
        p.update(status=status, done=f"{datetime.date.today():%Y-%m-%d}" if status == "done" else "")
        self.app.save()
        self.refresh()
        self.load(self.sel)

    def complete(self):
        self.set_status("done")

    def reopen(self):
        self.set_status("active")

    def open_folder(self):
        if self.sel is None or self.sel < 0:
            return
        folder = self.folder(self.projects[self.sel])
        if not folder:
            return
        os.makedirs(folder, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(folder)
        else:
            os.system(f'{"open" if sys.platform == "darwin" else "xdg-open"} "{folder}"')


class Stopped(Exception):
    """사용자가 중지를 눌렀다"""


class CleanupTab:
    """모은 폴더를 한 번에 정리: 중복 → txt 모으기 → 규칙 → 이름+시기로 묶기"""
    PARTIAL = "◪"

    def __init__(self, app, parent):
        self.app = app
        c = app.data["cleanup"]
        self.staging = tk.StringVar(value=c["staging"])
        self.output = tk.StringVar(value=c["output"])
        self.window = tk.StringVar(value=str(c["window"]))
        self.query = tk.StringVar()
        self.query_job = None
        self.groups = None
        self.cache = {}
        self.ov = {"checked": {}, "group": {}}  # 직접 고친 내용. 다시 분석해도 적용한다
        self.q = queue.Queue()
        self.build(parent)
        for v in (self.staging, self.output, self.window):
            v.trace_add("write", lambda *_: self.save_cfg())
        self.query.trace_add("write", lambda *_: self.on_query())

    @property
    def cfg(self):
        return self.app.data["cleanup"]

    def build(self, page):
        top = ttk.Frame(page, padding=8)
        top.pack(fill="x")
        for row, (label, var) in enumerate((("모은 폴더", self.staging), ("결과 폴더", self.output))):
            ttk.Label(top, text=label, width=12).grid(row=row, column=0, sticky="w")
            ttk.Entry(top, textvariable=var).grid(row=row, column=1, sticky="we", padx=4, pady=2)
            ttk.Button(top, text="찾기", command=lambda v=var: self.app.pick(v)).grid(row=row, column=2)
        wf = ttk.Frame(top)
        wf.grid(row=2, column=1, sticky="w", pady=2)
        ttk.Spinbox(wf, from_=1, to=180, width=4, textvariable=self.window).pack(side="left")
        ttk.Label(wf, text="일 안에 만든 비슷한 이름의 파일은 한 묶음").pack(side="left", padx=4)
        top.columnconfigure(1, weight=1)
        fit(ttk.Label(top, foreground=HINT, justify="left", text=(
            "순서: 내용이 같은 파일은 _중복 → txt는 _텍스트모음 → '규칙' 탭의 규칙(미분류 제외) → 나머지는 이름과 시기로 묶어 tasks/연-월\n"
            "날짜는 파일명 → 위 폴더명 → 수정일 순서로 읽어요. 모은 폴더 바로 아래 폴더는 통째로 옮기고, '폴더 풀기'를 하면 안의 파일을 하나씩 정리해요.\n"
            "규칙의 이동 위치가 비었거나 상대경로면 결과 폴더 아래로 가요. (예: 참고자료/방화벽/Palo)"))
        ).grid(row=3, column=0, columnspan=3, sticky="we", pady=(4, 0))

        bar = ttk.Frame(page, padding=(8, 4))
        bar.pack(fill="x")
        self.b_analyze = ttk.Button(bar, text="분석", command=self.analyze)
        self.b_analyze.pack(side="left")
        self.b_run = ttk.Button(bar, text="실행", command=self.run, style="Accent.TButton")
        self.b_run.pack(side="left", padx=4)
        self.b_stop = ttk.Button(bar, text="중지", command=self.app.request_stop, state="disabled")
        self.b_stop.pack(side="left", padx=(0, 4))
        self.b_undo = ttk.Button(bar, text="실행 되돌리기…", command=lambda: self.app.undo(self))
        self.b_undo.pack(side="left", padx=(0, 12))
        self.edit_buttons = []
        for text, cmd in (("묶음 이름 바꾸기", self.rename), ("묶음 합치기", self.merge), ("폴더 풀기/묶기", self.explode),
                          ("모두 선택", lambda: self.check_all(True)), ("모두 해제", lambda: self.check_all(False))):
            b = ttk.Button(bar, text=text, command=cmd)
            b.pack(side="left", padx=2)
            self.edit_buttons.append(b)
        self.status = ttk.Label(page, text="모은 폴더와 결과 폴더를 정하고 분석을 누르세요.", padding=(8, 0))
        self.status.pack(fill="x")
        sf = ttk.Frame(page, padding=(8, 6, 8, 0))
        sf.pack(fill="x")
        ttk.Label(sf, text="찾기").pack(side="left")
        self.e_query = ttk.Entry(sf, textvariable=self.query, width=30)
        self.e_query.pack(side="left", padx=4)
        self.e_query.bind("<Escape>", lambda e: self.query.set(""))
        self.found = ttk.Label(sf, foreground=HINT)
        self.found.pack(side="left", padx=4)
        ttk.Button(sf, text="모두 접기", command=lambda: self.open_all(False)).pack(side="right")
        ttk.Button(sf, text="모두 펼치기", command=lambda: self.open_all(True)).pack(side="right", padx=4)

        fit(ttk.Label(page, foreground=HINT, padding=(8, 0, 8, 6), text=(
            "✓ 칸을 누르거나 줄을 고르고 스페이스를 누르면 실행에서 빼거나 넣어요. "
            "묶음 이름은 더블클릭으로 바꾸고, 여러 묶음이나 파일을 고른 뒤 '묶음 합치기'로 한 묶음에 넣어요."))).pack(side="bottom", fill="x")
        res = ttk.Frame(page, padding=8)
        res.pack(fill="both", expand=True)
        cols = ("✓", "날짜", "근거", "원래 위치", "이동 위치")
        self.tree = ttk.Treeview(res, columns=cols, show="tree headings", selectmode="extended")
        self.tree.heading("#0", text="묶음 / 이름")
        self.tree.column("#0", width=340)
        for c, w in zip(cols, (32, 85, 55, 220, 330)):
            self.tree.column(c, width=w, anchor="center" if c in ("✓", "날짜", "근거") else "w", stretch=c in ("원래 위치", "이동 위치"))
        self.set_headings(("✓", "날짜", "근거", "원래 위치", "이동 위치"))
        self.tree.tag_configure("keep", foreground=MUTED)
        self.tree.tag_configure("group", font=self.app.bold)
        self.tree.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(res, command=self.tree.yview)
        sb.pack(side="left", fill="y")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.bind("<Button-1>", self.on_click)
        self.tree.bind("<space>", lambda e: self.toggle(self.tree.selection()))
        self.tree.bind("<Double-1>", self.on_double)

    def set_headings(self, names):
        for c, n in zip(("✓", "날짜", "근거", "원래 위치", "이동 위치"), names):
            self.tree.heading(c, text=n)

    # ---------- 설정 ----------
    def save_cfg(self):
        try:
            window = max(1, int(self.window.get()))
        except ValueError:
            window = self.cfg["window"]
        if norm(self.staging.get().strip()) != norm(self.cfg["staging"]):
            self.ov = {"checked": {}, "group": {}}  # 다른 폴더면 고친 내용은 의미가 없다
        self.cfg.update(staging=self.staging.get().strip().replace("\\", "/"),
                        output=self.output.get().strip().replace("\\", "/"), window=window)
        self.app.save()

    def invalidate(self):
        if self.groups is not None:
            self.groups = None
            text = "설정이나 규칙이 바뀌었어요. 분석을 다시 해 주세요."
            if self.edits():
                text += f" 직접 고친 내용 {self.edits()}개는 다시 분석할 때 그대로 적용해요."
            self.status.config(text=text)

    def edits(self):
        return len(self.ov["checked"]) + len(self.ov["group"])

    def set_busy(self, b):
        for w in [self.b_analyze, self.b_run] + self.edit_buttons:
            w.config(state="disabled" if b else "normal")

    # ---------- 분석 ----------
    def analyze(self):
        if self.app.busy or not self.app.confirm_leave():
            return
        self.save_cfg()
        err = check_cleanup(self.cfg, self.app.rules)
        if err:
            messagebox.showwarning("대청소", err)
            return
        cfg = json.loads(json.dumps(self.cfg))
        rules = json.loads(json.dumps(self.app.rules))
        projects = json.loads(json.dumps(self.app.data["projects"]))
        self.app.stop = stop = threading.Event()
        self.app.set_busy(True, stoppable=True)
        self.tree.delete(*self.tree.get_children())
        self.status.config(text="읽는 중...")

        def say(text):
            if stop.is_set():
                raise Stopped
            self.q.put(("progress", text))

        def work():
            try:
                loose, bundles, problems = scan_staging(cfg["staging"], set(cfg["explode"]), say)
                dups = find_duplicates(loose, bundles, self.cache, say)
                say("묶는 중...")
                self.q.put(("done", build_cleanup(rules, cfg, loose, bundles, dups, projects), problems))
            except Stopped:
                self.q.put(("stopped",))
            except Exception as e:
                self.q.put(("error", str(e)))

        threading.Thread(target=work, daemon=True).start()
        self.app.root.after(100, self.poll)

    def poll(self):
        try:
            while True:
                msg = self.q.get_nowait()
                if msg[0] == "progress":
                    self.status.config(text=msg[1])
                    continue
                self.app.set_busy(False)
                if msg[0] == "error":
                    self.status.config(text=f"분석하다 멈췄어요: {msg[1]}")
                    return
                if msg[0] == "stopped":
                    self.status.config(text="분석을 중지했어요. 아무것도 옮기지 않았어요.")
                    return
                self.groups = msg[1]
                applied, missed = apply_overrides(self.groups, self.ov, self.cfg["output"])
                self.fill()
                if applied or missed:
                    note = f" · 직접 고친 내용 {applied}개 다시 적용"
                    if missed:
                        note += f", {missed}개는 해당 항목이 없어 못 함"
                    self.status.config(text=self.status.cget("text") + note)
                if msg[2]:
                    messagebox.showwarning("읽지 못한 항목", "\n".join(msg[2][:20]))
                return
        except queue.Empty:
            pass
        self.app.root.after(100, self.poll)

    # ---------- 목록 ----------
    def short(self, path):
        out = self.cfg["output"]
        try:
            rel = os.path.relpath(path, out)
        except ValueError:
            return path
        return path if rel.startswith("..") else rel

    def group_mark(self, g):
        if g["kind"] == "keep":
            return NOCHECK
        n = sum(1 for it in g["items"] if it["checked"])
        return CHECK if n == len(g["items"]) else (UNCHECK if n == 0 else self.PARTIAL)

    def group_text(self, g):
        return f"{g['label']}  ({len(g['items'])}개)"

    def item_values(self, g, it):
        mark = NOCHECK if g["kind"] == "keep" else (CHECK if it["checked"] else UNCHECK)
        where = os.path.dirname(it["rel"]) or "(모은 폴더)"
        return (mark, f"{it['date']:%Y-%m-%d}", it["src"], where, self.short(it["folder"]) if it["folder"] else "(그대로 둠)")

    def item_text(self, it):
        text = it["name"]
        if it["kind"] == "bundle":
            text += f"  [폴더 · 파일 {it['count']}개]"
        if it.get("keeper"):
            try:
                keeper = os.path.relpath(it["keeper"], self.cfg["staging"]).replace("\\", "/")
            except ValueError:
                keeper = it["keeper"]
            text += f"  = {keeper} 와 같아서 그쪽을 남김"
        return text

    def fill(self, open_label=None):
        """묶음 목록을 다시 그린다. 찾기 칸에 글자가 있으면 이름·묶음·원래 위치에 그 글자가 든 것만 보인다."""
        self.set_headings(("✓", "날짜", "근거", "원래 위치", "이동 위치"))
        self.tree.delete(*self.tree.get_children())
        q = self.query.get().strip().casefold()
        shown = 0
        for gi, g in enumerate(self.groups):
            whole = not q or q in g["label"].casefold()
            items = [(ii, it) for ii, it in enumerate(g["items"])
                     if whole or q in it["name"].casefold() or q in it["rel"].casefold()]
            if not items:
                continue
            gid = f"g{gi}"
            self.tree.insert("", "end", iid=gid, text=self.group_text(g), open=g["label"] == open_label or bool(q and not whole),
                             values=(self.group_mark(g), "", "", "", self.short(g["folder"]) if g["folder"] else ""),
                             tags=("group", "keep") if g["kind"] == "keep" else ("group",))
            for ii, it in items:
                self.tree.insert(gid, "end", iid=f"i{gi}_{ii}", text=self.item_text(it), values=self.item_values(g, it),
                                 tags=("keep",) if g["kind"] == "keep" else ())
            shown += len(items)
        self.found.config(text=f"{shown}개 보임 · Esc로 지우기" if q else "")
        self.update_count()

    def on_query(self):
        if self.query_job:
            self.app.root.after_cancel(self.query_job)
        self.query_job = self.app.root.after(250, lambda: self.groups is not None and not self.app.busy and self.fill())

    def open_all(self, on):
        for gid in self.tree.get_children():
            self.tree.item(gid, open=on)

    def update_count(self):
        if self.groups is None:
            return
        kinds = {}
        for g in self.groups:
            kinds[g["kind"]] = kinds.get(g["kind"], 0) + len(g["items"])
        moves = sum(1 for g in self.groups if g["kind"] != "keep" for it in g["items"] if it["checked"])
        total = sum(kinds.values())
        tasks = sum(1 for g in self.groups if g["kind"] == "group")
        parts = [f"전체 {total}개 중 이동 예정 {moves}개", f"중복 {kinds.get('dup', 0)}", f"텍스트 {kinds.get('txt', 0)}",
                 f"규칙 {kinds.get('rule', 0)}", f"기존 폴더 {kinds.get('bundle', 0)}",
                 f"묶음 {tasks}개({kinds.get('group', 0)}개 파일)", f"낱개 {kinds.get('single', 0)}"]
        if kinds.get("keep"):
            parts.append(f"그대로 둠 {kinds['keep']}")
        self.status.config(text=" · ".join(parts))

    def locate(self, iid):
        """iid → (묶음 번호, 항목 번호 또는 None)"""
        if iid.startswith("g"):
            return int(iid[1:]), None
        gi, ii = iid[1:].split("_")
        return int(gi), int(ii)

    def refresh_group(self, gi):
        g = self.groups[gi]
        if not self.tree.exists(f"g{gi}"):
            return
        self.tree.item(f"g{gi}", text=self.group_text(g),
                       values=(self.group_mark(g), "", "", "", self.short(g["folder"]) if g["folder"] else ""))
        for ii, it in enumerate(g["items"]):
            if self.tree.exists(f"i{gi}_{ii}"):  # 찾기로 숨긴 항목은 건너뜀
                self.tree.item(f"i{gi}_{ii}", values=self.item_values(g, it))

    # ---------- 고치기 ----------
    def ready(self):
        return self.groups is not None and not self.app.busy

    def toggle(self, iids):
        if not self.ready():
            return
        touched = set()
        for iid in iids:
            gi, ii = self.locate(iid)
            g = self.groups[gi]
            if g["kind"] == "keep":
                continue
            items = g["items"] if ii is None else [g["items"][ii]]
            on = not all(it["checked"] for it in items)
            for it in items:
                it["checked"] = on
                self.ov["checked"][it["path"]] = on
            touched.add(gi)
        for gi in touched:
            self.refresh_group(gi)
        self.update_count()

    def check_all(self, on):
        """보이는 항목 전부 (찾기 중이면 찾은 것만)"""
        if not self.ready():
            return
        for gi, g in enumerate(self.groups):
            if g["kind"] != "keep" and self.tree.exists(f"g{gi}"):
                for ii, it in enumerate(g["items"]):
                    if self.tree.exists(f"i{gi}_{ii}"):
                        it["checked"] = on
                        self.ov["checked"][it["path"]] = on
                self.refresh_group(gi)
        self.update_count()

    def on_click(self, e):
        if self.tree.identify_region(e.x, e.y) == "cell" and self.tree.identify_column(e.x) == "#1":
            iid = self.tree.identify_row(e.y)
            if iid:
                self.toggle([iid])
                return "break"

    def on_double(self, e):
        iid = self.tree.identify_row(e.y)
        if iid and iid.startswith("g") and self.tree.identify_column(e.x) == "#0" and self.groups:
            if self.groups[self.locate(iid)[0]]["kind"] == "group":
                self.tree.selection_set(iid)
                self.rename()
                return "break"

    def ask_name(self, title, initial):
        from tkinter import simpledialog
        name = simpledialog.askstring(title, "묶음 이름 (폴더 이름이 돼요):", initialvalue=initial, parent=self.app.root)
        if name is None:
            return None
        name = name.strip()
        err = name_error(name)
        if err:
            messagebox.showwarning(title, err.replace("규칙명", "묶음 이름"))
            return None
        return name

    def label_taken(self, label, skip=None):
        return any(g["label"].lower() == label.lower() for g in self.groups if g is not skip)

    def rename(self):
        if not self.ready():
            return
        sel = [self.locate(i) for i in self.tree.selection()]
        gis = {gi for gi, ii in sel if ii is None}
        if len(gis) != 1 or self.groups[next(iter(gis))]["kind"] != "group":
            messagebox.showinfo("묶음 이름 바꾸기", "tasks 아래 묶음을 하나 골라 주세요.")
            return
        gi = gis.pop()
        g = self.groups[gi]
        name = self.ask_name("묶음 이름 바꾸기", os.path.basename(g["folder"]))
        if not name:
            return
        month_dir = os.path.dirname(g["folder"])
        label = f"tasks/{os.path.basename(month_dir)}/{name}"
        if self.label_taken(label, skip=g):
            messagebox.showwarning("묶음 이름 바꾸기", "같은 달에 같은 이름의 묶음이 있어요. '묶음 합치기'를 쓰세요.")
            return
        g.update(label=label, folder=os.path.join(month_dir, name))
        for it in g["items"]:
            it["folder"] = g["folder"]
            self.ov["group"][it["path"]] = label
        self.refresh_group(gi)

    def merge(self):
        if not self.ready():
            return
        sel = [self.locate(i) for i in self.tree.selection()]
        movable = ("group", "single")
        target = next((gi for gi, ii in sel if ii is None and self.groups[gi]["kind"] == "group"), None)
        picked = []
        for gi, ii in sel:
            g = self.groups[gi]
            if g["kind"] not in movable or gi == target:
                continue
            for it in (g["items"] if ii is None else [g["items"][ii]]):
                if it not in picked:
                    picked.append(it)
        if not picked:
            messagebox.showinfo("묶음 합치기", "tasks 아래의 묶음이나 낱개 파일을 두 개 이상 골라 주세요.\n"
                                           "고른 것 중 첫 묶음으로 모으고, 묶음이 없으면 새 묶음을 만들어요.")
            return
        if target is None:
            first = min(picked, key=lambda it: it["date"])
            name = self.ask_name("새 묶음", display_name(first["name"]) or "")
            if not name:
                return
            month = f"{first['date']:%Y-%m}"
            label = f"tasks/{month}/{name}"
            if self.label_taken(label):
                messagebox.showwarning("묶음 합치기", "같은 달에 같은 이름의 묶음이 있어요. 그 묶음도 함께 골라 주세요.")
                return
            tg = {"label": label, "kind": "group", "folder": os.path.join(self.cfg["output"], "tasks", month, name), "items": []}
            self.groups.append(tg)
        else:
            tg = self.groups[target]
        for g in self.groups:
            if g is not tg:
                g["items"] = [it for it in g["items"] if not any(it is p for p in picked)]
        for it in picked:
            it["folder"] = tg["folder"]
            tg["items"].append(it)
        for it in tg["items"]:
            self.ov["group"][it["path"]] = tg["label"]
        tg["items"].sort(key=lambda it: it["date"])
        self.groups = [g for g in self.groups if g["items"]]
        self.fill(open_label=tg["label"])
        gid = f"g{self.groups.index(tg)}"
        if self.tree.exists(gid):
            self.tree.selection_set(gid)
            self.tree.see(gid)

    def explode(self):
        if not self.ready():
            return
        sel = [self.locate(i) for i in self.tree.selection()]
        names, undo = set(), set()
        for gi, ii in sel:
            items = self.groups[gi]["items"] if ii is None else [self.groups[gi]["items"][ii]]
            for it in items:
                if it["kind"] == "bundle":
                    names.add(it["name"])
                elif it.get("top") in self.cfg["explode"]:
                    undo.add(it["top"])
        if not names and not undo:
            messagebox.showinfo("폴더 풀기/묶기", "기존 폴더를 고르면 풀어서 안의 파일을 하나씩 정리해요.\n"
                                            "푼 폴더에서 나온 파일을 고르면 다시 폴더째로 옮기게 돼요.")
            return
        self.cfg["explode"] = sorted((set(self.cfg["explode"]) | names) - undo)
        self.app.save()
        self.analyze()

    # ---------- 실행 ----------
    def run(self):
        if self.app.busy or not self.app.confirm_leave():
            return
        if self.groups is None:
            self.analyze()
            return
        n = sum(1 for g in self.groups if g["kind"] != "keep" for it in g["items"] if it["checked"])
        if not n:
            messagebox.showinfo("대청소", "옮길 항목이 없어요.")
            return
        if not messagebox.askyesno("대청소", f"{n}개를 결과 폴더로 옮길까요?\n{self.cfg['output']}"):
            return
        groups, output = self.groups, self.cfg["output"]
        self.app.start(lambda report: execute_cleanup(groups, output, report, self.app.stop), n, "옮기는 중", self, stoppable=True)

    # 실행 결과 표시 (App.start가 부른다)
    def begin(self):
        self.set_headings(("", "", "결과", "원래 위치", "옮긴 위치"))
        self.tree.delete(*self.tree.get_children())

    def add_row(self, row):
        label, path, dest, state = row
        iid = self.tree.insert("", "end", text=os.path.basename(path),
                               values=("", "", state, os.path.dirname(path), self.short(dest)))
        self.tree.see(iid)

    def set_status(self, text):
        self.status.config(text=text)

    def finished(self):
        self.ov = {"checked": {}, "group": {}}  # 옮긴 뒤라 예전 경로는 더 쓸 일이 없다


if __name__ == "__main__":
    if "--auto" in sys.argv[1:]:
        sys.exit(auto_run())
    root = tk.Tk()
    App(root)
    root.mainloop()

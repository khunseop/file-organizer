import json, os, re, sys, shutil, threading, queue, datetime
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

if getattr(sys, "frozen", False):
    BASE = os.path.dirname(sys.executable)
else:
    BASE = os.path.dirname(os.path.abspath(__file__))
RULES_FILE = os.path.join(BASE, "rules.json")
LOGDIR = os.path.join(BASE, "logs")
FALLBACK = "미분류"
DATE_LABELS = {"N": "없음", "M": "월별", "Y": "일별"}
ACTIONS = ("move", "keep")
CHECK, UNCHECK, NOCHECK = "☑", "☐", "—"

# 옮기지 않는 파일: 받는 중인 파일, 임시/시스템 파일
SKIP_PREFIXES = ("~$", ".")
SKIP_SUFFIXES = (".crdownload", ".part", ".partial", ".download", ".opdownload", ".tmp")
SKIP_NAMES = {"desktop.ini", "thumbs.db"}
BAD_CHARS = '<>:"/\\|?*'
RESERVED = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}


def new_rule(name="", keywords=None, exts=None, dest="", date="N", action="move", word=False):
    return {"name": name, "keywords": list(keywords or []), "exts": list(exts or []),
            "dest": dest, "date": date, "action": action, "word": word}


DEFAULT = {"sources": [], "dst": "", "skip_today": False, "dirs": True,
           "rules": [new_rule(FALLBACK, date="Y")]}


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
    data["skip_today"] = bool(raw.get("skip_today", False))
    data["dirs"] = bool(raw.get("dirs", True))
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
        rule = new_rule(name, keyword_list(r.get("keywords")),
                        ext_list(r.get("exts", r.get("extensions"))),
                        str(r.get("dest") or ""), date if date in DATE_LABELS else "N",
                        action if action in ACTIONS else "move", bool(r.get("word", False)))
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
    rules.append(fallback or new_rule(FALLBACK, date="Y"))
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
    return rule["dest"] or os.path.join(dst, rule["name"])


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
    movers = [r for r in data["rules"] if r["action"] == "move"]
    if any(not r["dest"] for r in movers):
        if not dst:
            return "대상 기본폴더를 지정해 주세요. (이동 위치가 비어 있는 규칙이 있어요)"
        if not os.path.isabs(dst):
            return f"대상 기본폴더는 전체 경로로 적어 주세요: {dst}"
    for r in movers:
        if r["dest"] and not os.path.isabs(r["dest"]):
            return f"'{r['name']}' 규칙의 이동 위치는 전체 경로로 적어 주세요: {r['dest']}"
        base = rule_base(r, dst)
        for s in sources:
            if inside(base, s):
                return f"'{r['name']}' 규칙의 이동 위치가 원본 폴더 안에 있어요:\n{base}"
    return None


def make_plan(data):
    """([{rule, path, folder, keep}], [문제])"""
    today = datetime.date.today()
    compiled = compile_rules(data["rules"])
    plan, problems = [], []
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
            if data["skip_today"] and mtime.date() == today:
                continue
            r = match_rule(compiled, e.name, is_dir)
            if not r:
                continue
            keep = r["action"] == "keep"
            plan.append({"rule": r["name"], "path": e.path, "keep": keep,
                         "folder": "" if keep else target_folder(r, data["dst"], mtime)})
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


def execute(plan, report=lambda row: None):
    """[(규칙명, 원본, 폴더)]를 옮긴다. 옮긴 내역은 되돌리기용 기록에 한 줄씩 남긴다.
    (결과 목록, 로그 경로, 로그 오류)"""
    results = []
    log = Log("실행")
    record = None
    try:
        os.makedirs(run_dir(), exist_ok=True)
        record = open(os.path.join(run_dir(), f"{datetime.datetime.now():%Y%m%d-%H%M%S}.jsonl"), "a", encoding="utf-8")
    except OSError as e:
        log.error = log.error or f"되돌리기 기록 실패: {e}"
    try:
        for rule, path, folder in plan:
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


def read_run(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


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


# ---------- 화면 ----------
class App:
    def __init__(self, root):
        self.root = root
        root.title("파일 정리")
        root.geometry("1150x840")
        root.minsize(940, 680)
        self.data, notice = load_settings()
        self.sel = None          # 편집 중인 규칙 번호, -1은 새 규칙
        self.dirty = False
        self.loading = False
        self.busy = False
        self.plan = None         # 미리보기 결과. 설정이 바뀌면 None
        self.hits = {}
        self.q = queue.Queue()

        self.dst = tk.StringVar(value=self.data["dst"])
        self.skip_today = tk.BooleanVar(value=self.data["skip_today"])
        self.dirs = tk.BooleanVar(value=self.data["dirs"])
        self.f_name, self.f_ext, self.f_dest = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.f_date = tk.StringVar(value="N")
        self.f_action = tk.StringVar(value="move")
        self.f_word = tk.BooleanVar(value=False)

        self.build()
        self.refresh_sources()
        self.refresh(0)
        self.update_undo()
        for v in (self.dst, self.skip_today, self.dirs):
            v.trace_add("write", lambda *_: self.save())
        for v in (self.f_name, self.f_ext, self.f_dest, self.f_date, self.f_action, self.f_word):
            v.trace_add("write", lambda *_: self.on_form_change())
        self.dst.trace_add("write", lambda *_: (self.refresh(self.sel), self.update_example()))
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        if notice:
            root.after(200, lambda: messagebox.showwarning("rules.json", notice))

    def build(self):
        top = ttk.Frame(self.root, padding=8)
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
        opt = ttk.Frame(top)
        opt.grid(row=2, column=1, sticky="w")
        ttk.Checkbutton(opt, text="폴더도 이동", variable=self.dirs).pack(side="left")
        ttk.Checkbutton(opt, text="오늘 수정한 파일 제외", variable=self.skip_today).pack(side="left", padx=12)

        paned = ttk.PanedWindow(self.root, orient="horizontal")
        paned.pack(fill="both", expand=True, padx=8)

        left = ttk.LabelFrame(paned, text="규칙 (위에서부터 먼저 적용 · 미분류는 항상 마지막)", padding=6)
        cols = ("순위", "규칙명", "조건", "이동 위치", "건수", "상태")
        self.tree = ttk.Treeview(left, columns=cols, show="headings", height=12, selectmode="browse")
        for c, w in zip(cols, (40, 100, 180, 230, 45, 140)):
            self.tree.heading(c, text=c)
            self.tree.column(c, width=w, anchor="center" if c in ("순위", "건수") else "w")
        self.tree.tag_configure("warn", foreground="#c0392b")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        lb = ttk.Frame(left)
        lb.pack(fill="x", pady=(6, 0))
        ttk.Button(lb, text="새 규칙", command=self.new).pack(side="left")
        ttk.Button(lb, text="▲", width=3, command=lambda: self.move(-1)).pack(side="left", padx=(8, 0))
        ttk.Button(lb, text="▼", width=3, command=lambda: self.move(1)).pack(side="left")
        ttk.Button(lb, text="삭제", command=self.delete).pack(side="right")
        ttk.Label(lb, text="건수는 미리보기 기준", foreground="gray").pack(side="right", padx=8)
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
        ttk.Radiobutton(af, text="그대로 두기 (원본에 남김)", value="keep", variable=self.f_action).pack(side="left")

        ttk.Label(form, text="키워드").grid(row=2, column=0, sticky="nw", pady=2)
        kwf = ttk.Frame(form)
        kwf.grid(row=2, column=1, columnspan=2, sticky="nsew", pady=2)
        self.t_kw = tk.Text(kwf, height=7, width=30, wrap="none", undo=True)
        ks = ttk.Scrollbar(kwf, command=self.t_kw.yview)
        self.t_kw.configure(yscrollcommand=ks.set)
        self.t_kw.pack(side="left", fill="both", expand=True)
        ks.pack(side="left", fill="y")
        self.t_kw.bind("<<Modified>>", self.on_kw_modified)
        ttk.Label(form, text="한 줄에 하나 · 대소문자 무시 · 하나만 들어 있어도 일치",
                  foreground="gray").grid(row=3, column=1, columnspan=2, sticky="w")
        self.c_word = ttk.Checkbutton(form, text="영문·숫자는 단어 단위로만 (FW가 fwd에는 안 걸림)", variable=self.f_word)
        self.c_word.grid(row=4, column=1, columnspan=2, sticky="w")

        ttk.Label(form, text="확장자").grid(row=5, column=0, sticky="w", pady=(6, 2))
        self.e_ext = ttk.Entry(form, textvariable=self.f_ext)
        self.e_ext.grid(row=5, column=1, columnspan=2, sticky="we", pady=(6, 2))
        ttk.Label(form, text="예: pdf, xlsx · 비우면 모든 확장자 · 키워드와 함께 쓰면 둘 다 맞아야 함",
                  foreground="gray").grid(row=6, column=1, columnspan=2, sticky="w")

        ttk.Label(form, text="이동 위치").grid(row=7, column=0, sticky="w", pady=(6, 2))
        self.e_dest = ttk.Entry(form, textvariable=self.f_dest)
        self.e_dest.grid(row=7, column=1, sticky="we", pady=(6, 2))
        self.b_dest = ttk.Button(form, text="찾기", command=lambda: self.pick(self.f_dest))
        self.b_dest.grid(row=7, column=2, padx=(4, 0))
        self.dest_hint = ttk.Label(form, foreground="gray")
        self.dest_hint.grid(row=8, column=1, columnspan=2, sticky="w")

        ttk.Label(form, text="날짜 폴더").grid(row=9, column=0, sticky="w", pady=(6, 2))
        df = ttk.Frame(form)
        df.grid(row=9, column=1, columnspan=2, sticky="w", pady=(6, 2))
        self.r_date = []
        for code in ("N", "M", "Y"):
            rb = ttk.Radiobutton(df, text=DATE_LABELS[code], value=code, variable=self.f_date)
            rb.pack(side="left", padx=(0, 10))
            self.r_date.append(rb)
        ttk.Label(form, text="예시").grid(row=10, column=0, sticky="nw")
        self.example = ttk.Label(form, wraplength=380, justify="left")
        self.example.grid(row=10, column=1, columnspan=2, sticky="w")

        fb = ttk.Frame(form)
        fb.grid(row=11, column=0, columnspan=3, sticky="we", pady=(10, 0))
        self.b_apply = ttk.Button(fb, text="적용", command=self.apply)
        self.b_apply.pack(side="right")
        self.b_cancel = ttk.Button(fb, text="취소", command=self.cancel)
        self.b_cancel.pack(side="right", padx=4)
        self.form_msg = ttk.Label(fb, foreground="#c0392b", wraplength=280, justify="left")
        self.form_msg.pack(side="left", fill="x", expand=True)
        form.columnconfigure(1, weight=1)
        form.rowconfigure(2, weight=1)
        paned.add(form, weight=2)

        bar = ttk.Frame(self.root, padding=8)
        bar.pack(fill="x")
        self.b_preview = ttk.Button(bar, text="미리보기", command=self.preview)
        self.b_preview.pack(side="left")
        self.b_run = ttk.Button(bar, text="실행", command=self.run)
        self.b_run.pack(side="left", padx=6)
        self.b_all = ttk.Button(bar, text="모두 선택", command=lambda: self.check_all(True))
        self.b_all.pack(side="left", padx=(12, 0))
        self.b_none = ttk.Button(bar, text="모두 해제", command=lambda: self.check_all(False))
        self.b_none.pack(side="left", padx=4)
        self.b_undo = ttk.Button(bar, text="마지막 실행 되돌리기", command=self.undo)
        self.b_undo.pack(side="left", padx=(12, 0))
        ttk.Button(bar, text="로그 폴더", command=self.open_logs).pack(side="left", padx=4)
        self.status = ttk.Label(bar, text="")
        self.status.pack(side="right")

        res = ttk.Frame(self.root, padding=(8, 0, 8, 8))
        res.pack(fill="both", expand=True)
        rcols = ("✓", "규칙", "이름", "원본 폴더", "이동 위치", "결과")
        self.result = ttk.Treeview(res, columns=rcols, show="headings", height=9)
        for c, w in zip(rcols, (32, 90, 240, 200, 380, 120)):
            self.result.heading(c, text=c)
            self.result.column(c, width=w, anchor="center" if c == "✓" else "w", stretch=c != "✓")
        self.result.tag_configure("keep", foreground="gray")
        self.result.pack(side="left", fill="both", expand=True)
        rs = ttk.Scrollbar(res, command=self.result.yview)
        rs.pack(side="left", fill="y")
        self.result.configure(yscrollcommand=rs.set)
        self.result.bind("<Button-1>", self.on_result_click)
        self.result.bind("<space>", lambda e: self.toggle(self.result.selection()))
        ttk.Label(self.root, text="✓ 칸을 누르거나 줄을 고르고 스페이스를 누르면 실행에서 빼거나 넣을 수 있어요",
                  foreground="gray", padding=(8, 0, 8, 6)).pack(anchor="w")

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
        self.data.update(dst=self.dst.get().strip(), skip_today=self.skip_today.get(), dirs=self.dirs.get())
        try:
            save_settings(self.data)
        except Exception as e:
            self.status.config(text=f"저장 실패: {e}")
        self.invalidate()

    def invalidate(self):
        """설정이 바뀌면 미리보기와 건수는 더 이상 맞지 않는다."""
        if self.plan is not None:
            self.plan = None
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
        else:
            dst = self.dst.get().strip()
            where = rule_base(r, dst) if (r["dest"] or dst) else "(대상 기본폴더 없음)"
            if r["date"] != "N":
                where += f"  [{DATE_LABELS[r['date']]}]"
        return cond, where

    def refresh(self, select=None):
        self.tree.delete(*self.tree.get_children())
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

    def selected(self):
        sel = self.tree.selection()
        return int(sel[0]) if sel else None

    def on_select(self, _):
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
        self.loading = False
        self.set_dirty(False)
        if fb:
            msg = "미분류는 동작, 이동 위치, 날짜 폴더만 바꿀 수 있어요."
        elif i in getattr(self, "shadow", {}):
            msg = f"위의 '{self.shadow[i]}' 규칙이 이 규칙에 맞는 파일을 모두 먼저 가져가요. 순서나 조건을 확인해 주세요."
        else:
            msg = ""
        self.form_msg.config(text=msg)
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
                        self.f_word.get())

    def update_example(self):
        r = self.form_rule()
        keep = r["action"] == "keep"
        state = "disabled" if keep else "normal"
        for w in [self.e_dest, self.b_dest] + self.r_date:
            w.config(state=state)
        dst = self.dst.get().strip()
        name = r["name"] or "규칙명"
        self.dest_hint.config(text=f"비우면 {os.path.join(dst, name)}" if dst else "비우면 대상 기본폴더/규칙명")
        if keep:
            self.example.config(text="맞는 파일은 원본 폴더에 그대로 둬요. (아래 규칙으로도 넘어가지 않음)")
        elif not r["dest"] and not dst:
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
        if r["action"] == "move" and r["dest"] and not os.path.isabs(r["dest"]):
            return "이동 위치는 전체 경로로 적어 주세요. (예: D:/작업/보고)"
        return None

    def apply(self):
        if self.sel is None:
            return False
        r = self.form_rule()
        err = self.rule_error(r, self.sel)
        if err:
            self.form_msg.config(text=err)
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
            self.form_msg.config(text="적용했어요.")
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
    def plan_row(self, it):
        mark = NOCHECK if it["keep"] else (CHECK if it["checked"] else UNCHECK)
        return (mark, it["rule"], os.path.basename(it["path"]), os.path.dirname(it["path"]),
                it["folder"] or "(그대로 둠)", "그대로 둠" if it["keep"] else ("예정" if it["checked"] else "제외"))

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
            self.hits[it["rule"]] = self.hits.get(it["rule"], 0) + 1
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
        self.start(lambda report: execute(todo, report), len(todo), "옮기는 중")

    def undo(self):
        if self.busy:
            return
        path = last_run()
        if not path:
            messagebox.showinfo("되돌리기", "되돌릴 실행 기록이 없어요.")
            return
        try:
            items = read_run(path)
        except Exception as e:
            messagebox.showerror("되돌리기", f"실행 기록을 읽지 못했어요.\n{e}")
            return
        stamp = os.path.basename(path)[:-len(".jsonl")]
        when = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]} {stamp[9:11]}:{stamp[11:13]}"
        if not messagebox.askyesno("되돌리기", f"{when} 실행에서 옮긴 {len(items)}개를 원래 자리로 돌려놓을까요?"):
            return
        self.start(lambda report: undo(path, report), len(items), "되돌리는 중")

    def start(self, job, total, label):
        self.invalidate()
        self.set_busy(True)
        self.result.delete(*self.result.get_children())
        self.total, self.label = total, label
        self.status.config(text=f"{label}... 0 / {total}")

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
                    rule, path, dest, state = msg[1]
                    self.result.insert("", "end", values=("", rule, os.path.basename(path), os.path.dirname(path), dest, state))
                    kids = self.result.get_children()
                    self.result.see(kids[-1])
                    self.status.config(text=f"{self.label}... {len(kids)} / {self.total}")
                elif msg[0] == "done":
                    _, results, log, log_err = msg
                    ok = sum(1 for r in results if r[3] in ("완료", "되돌림"))
                    text = f"완료 {ok} / 전체 {len(results)}"
                    text += f" · 로그 기록 실패: {log_err}" if log_err else f" · 로그 {log}"
                    self.status.config(text=text)
                    self.set_busy(False)
                    return
                else:
                    self.status.config(text=f"오류로 멈췄어요: {msg[1]}")
                    self.set_busy(False)
                    return
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def set_busy(self, b):
        self.busy = b
        for w in (self.b_preview, self.b_run, self.b_all, self.b_none):
            w.config(state="disabled" if b else "normal")
        self.update_undo()

    def update_undo(self):
        self.b_undo.config(state="normal" if not self.busy and last_run() else "disabled")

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


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()

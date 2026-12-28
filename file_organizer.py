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

# 옮기지 않는 파일: 받는 중인 파일, 임시/시스템 파일
SKIP_PREFIXES = ("~$", ".")
SKIP_SUFFIXES = (".crdownload", ".part", ".partial", ".download", ".opdownload", ".tmp")
SKIP_NAMES = {"desktop.ini", "thumbs.db"}
BAD_CHARS = '<>:"/\\|?*'
RESERVED = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}


def new_rule(name="", keywords=None, exts=None, dest="", date="N"):
    return {"name": name, "keywords": list(keywords or []), "exts": list(exts or []),
            "dest": dest, "date": date}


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
        rule = new_rule(name, keyword_list(r.get("keywords")),
                        ext_list(r.get("exts", r.get("extensions"))),
                        str(r.get("dest") or ""), date if date in DATE_LABELS else "N")
        if name == FALLBACK:
            fallback = fallback or rule
        elif any(x["name"] == name for x in rules):
            notes.append(f"같은 이름의 규칙 '{name}'이 또 있어 뒤의 것을 건너뛰었어요.")
        elif not rule["keywords"] and not rule["exts"]:
            notes.append(f"키워드도 확장자도 없는 규칙 '{name}'을 건너뛰었어요.")
        else:
            rules.append(rule)
    if fallback:
        fallback.update(keywords=[], exts=[])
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


def match_rule(rules, name, is_dir):
    low = name.lower()
    ext = "" if is_dir else os.path.splitext(name)[1].lstrip(".").lower()
    for r in rules:
        kws = [k.lower() for k in r["keywords"]]
        if kws and not any(k in low for k in kws):
            continue
        if r["exts"] and (is_dir or ext not in r["exts"]):
            continue
        return r
    return None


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
    if any(not r["dest"] for r in data["rules"]):
        if not dst:
            return "대상 기본폴더를 지정해 주세요. (이동 위치가 비어 있는 규칙이 있어요)"
        if not os.path.isabs(dst):
            return f"대상 기본폴더는 전체 경로로 적어 주세요: {dst}"
    for r in data["rules"]:
        if r["dest"] and not os.path.isabs(r["dest"]):
            return f"'{r['name']}' 규칙의 이동 위치는 전체 경로로 적어 주세요: {r['dest']}"
        base = rule_base(r, dst)
        for s in sources:
            if inside(base, s):
                return f"'{r['name']}' 규칙의 이동 위치가 원본 폴더 안에 있어요:\n{base}"
    return None


def make_plan(data):
    """[(규칙명, 원본 경로, 이동할 폴더)], [문제]"""
    today = datetime.date.today()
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
            r = match_rule(data["rules"], e.name, is_dir)
            if r:
                plan.append((r["name"], e.path, target_folder(r, data["dst"], mtime)))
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


def execute(plan, report=lambda row: None):
    """옮기면서 한 줄씩 로그에 남긴다. (결과 목록, 로그 경로, 로그 오류)"""
    results, log_err = [], None
    log = os.path.join(LOGDIR, datetime.date.today().strftime("%Y%m%d") + ".txt")
    try:
        os.makedirs(LOGDIR, exist_ok=True)
        f = open(log, "a", encoding="utf-8")
        f.write(f"===== {datetime.datetime.now():%Y-%m-%d %H:%M:%S} =====\n")
        f.flush()
    except OSError as e:
        f, log_err = None, str(e)
    try:
        for rule, path, folder in plan:
            try:
                if not os.path.lexists(path):
                    row = (rule, path, folder, "없음 (이미 옮겨졌거나 지워짐)")
                else:
                    os.makedirs(folder, exist_ok=True)
                    dest = unique_path(folder, os.path.basename(path))
                    shutil.move(path, dest)
                    row = (rule, path, dest, "완료")
            except Exception as e:
                row = (rule, path, folder, f"실패: {e}")
            results.append(row)
            report(row)
            if f:
                try:
                    f.write("\t".join(row) + "\n")
                    f.flush()
                except OSError as e:
                    log_err = str(e)
    finally:
        if f:
            f.close()
    return results, log, log_err


# ---------- 화면 ----------
class App:
    def __init__(self, root):
        self.root = root
        root.title("파일 정리")
        root.geometry("1100x800")
        root.minsize(900, 640)
        self.data, notice = load_settings()
        self.sel = None          # 편집 중인 규칙 번호, -1은 새 규칙
        self.dirty = False
        self.loading = False
        self.busy = False
        self.q = queue.Queue()

        self.dst = tk.StringVar(value=self.data["dst"])
        self.skip_today = tk.BooleanVar(value=self.data["skip_today"])
        self.dirs = tk.BooleanVar(value=self.data["dirs"])
        self.f_name, self.f_ext, self.f_dest = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.f_date = tk.StringVar(value="N")

        self.build()
        self.refresh_sources()
        self.refresh(0)
        for v in (self.dst, self.skip_today, self.dirs):
            v.trace_add("write", lambda *_: self.save())
        for v in (self.f_name, self.f_ext, self.f_dest, self.f_date):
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
        cols = ("순위", "규칙명", "조건", "이동 위치")
        self.tree = ttk.Treeview(left, columns=cols, show="headings", height=12, selectmode="browse")
        for c, w in zip(cols, (40, 100, 200, 260)):
            self.tree.heading(c, text=c)
            self.tree.column(c, width=w, anchor="center" if c == "순위" else "w")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        lb = ttk.Frame(left)
        lb.pack(fill="x", pady=(6, 0))
        ttk.Button(lb, text="새 규칙", command=self.new).pack(side="left")
        ttk.Button(lb, text="▲", width=3, command=lambda: self.move(-1)).pack(side="left", padx=(8, 0))
        ttk.Button(lb, text="▼", width=3, command=lambda: self.move(1)).pack(side="left")
        ttk.Button(lb, text="삭제", command=self.delete).pack(side="right")
        paned.add(left, weight=3)

        form = ttk.LabelFrame(paned, text="규칙 편집", padding=8)
        self.form = form
        ttk.Label(form, text="규칙명").grid(row=0, column=0, sticky="w")
        self.e_name = ttk.Entry(form, textvariable=self.f_name)
        self.e_name.grid(row=0, column=1, columnspan=2, sticky="we", pady=2)

        ttk.Label(form, text="키워드").grid(row=1, column=0, sticky="nw", pady=2)
        kwf = ttk.Frame(form)
        kwf.grid(row=1, column=1, columnspan=2, sticky="nsew", pady=2)
        self.t_kw = tk.Text(kwf, height=8, width=30, wrap="none", undo=True)
        ks = ttk.Scrollbar(kwf, command=self.t_kw.yview)
        self.t_kw.configure(yscrollcommand=ks.set)
        self.t_kw.pack(side="left", fill="both", expand=True)
        ks.pack(side="left", fill="y")
        self.t_kw.bind("<<Modified>>", self.on_kw_modified)
        ttk.Label(form, text="한 줄에 하나 · 대소문자 무시 · 파일명에 들어 있으면 일치",
                  foreground="gray").grid(row=2, column=1, columnspan=2, sticky="w")

        ttk.Label(form, text="확장자").grid(row=3, column=0, sticky="w", pady=(6, 2))
        self.e_ext = ttk.Entry(form, textvariable=self.f_ext)
        self.e_ext.grid(row=3, column=1, columnspan=2, sticky="we", pady=(6, 2))
        ttk.Label(form, text="예: pdf, xlsx · 비우면 모든 확장자 · 키워드와 함께 쓰면 둘 다 맞아야 함",
                  foreground="gray").grid(row=4, column=1, columnspan=2, sticky="w")

        ttk.Label(form, text="이동 위치").grid(row=5, column=0, sticky="w", pady=(6, 2))
        ttk.Entry(form, textvariable=self.f_dest).grid(row=5, column=1, sticky="we", pady=(6, 2))
        ttk.Button(form, text="찾기", command=lambda: self.pick(self.f_dest)).grid(row=5, column=2, padx=(4, 0))
        self.dest_hint = ttk.Label(form, foreground="gray")
        self.dest_hint.grid(row=6, column=1, columnspan=2, sticky="w")

        ttk.Label(form, text="날짜 폴더").grid(row=7, column=0, sticky="w", pady=(6, 2))
        df = ttk.Frame(form)
        df.grid(row=7, column=1, columnspan=2, sticky="w", pady=(6, 2))
        for code in ("N", "M", "Y"):
            ttk.Radiobutton(df, text=DATE_LABELS[code], value=code, variable=self.f_date).pack(side="left", padx=(0, 10))
        ttk.Label(form, text="예시").grid(row=8, column=0, sticky="nw")
        self.example = ttk.Label(form, wraplength=360, justify="left")
        self.example.grid(row=8, column=1, columnspan=2, sticky="w")

        fb = ttk.Frame(form)
        fb.grid(row=9, column=0, columnspan=3, sticky="we", pady=(10, 0))
        self.b_apply = ttk.Button(fb, text="적용", command=self.apply)
        self.b_apply.pack(side="right")
        self.b_cancel = ttk.Button(fb, text="취소", command=self.cancel)
        self.b_cancel.pack(side="right", padx=4)
        self.form_msg = ttk.Label(fb, foreground="#c0392b", wraplength=260, justify="left")
        self.form_msg.pack(side="left", fill="x", expand=True)
        form.columnconfigure(1, weight=1)
        form.rowconfigure(1, weight=1)
        paned.add(form, weight=2)

        bar = ttk.Frame(self.root, padding=8)
        bar.pack(fill="x")
        self.b_preview = ttk.Button(bar, text="미리보기", command=self.preview)
        self.b_preview.pack(side="left")
        self.b_run = ttk.Button(bar, text="실행", command=self.run)
        self.b_run.pack(side="left", padx=6)
        ttk.Button(bar, text="로그 폴더", command=self.open_logs).pack(side="left")
        self.status = ttk.Label(bar, text="")
        self.status.pack(side="right")

        res = ttk.Frame(self.root, padding=(8, 0, 8, 8))
        res.pack(fill="both", expand=True)
        rcols = ("규칙", "이름", "원본 폴더", "이동 위치", "결과")
        self.result = ttk.Treeview(res, columns=rcols, show="headings", height=9)
        for c, w in zip(rcols, (90, 240, 200, 380, 120)):
            self.result.heading(c, text=c)
            self.result.column(c, width=w)
        self.result.pack(side="left", fill="both", expand=True)
        rs = ttk.Scrollbar(res, command=self.result.yview)
        rs.pack(side="left", fill="y")
        self.result.configure(yscrollcommand=rs.set)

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

    # ---------- 규칙 목록 ----------
    def summary(self, r):
        if r["name"] == FALLBACK:
            cond = "(다른 규칙에 안 맞는 전부)"
        else:
            kws = r["keywords"]
            cond = ", ".join(kws[:3]) + (f" 외 {len(kws) - 3}개" if len(kws) > 3 else "")
            if r["exts"]:
                cond = (cond + " · " if cond else "") + "." + ", .".join(r["exts"])
        where = rule_base(r, self.dst.get().strip()) if (r["dest"] or self.dst.get().strip()) else "(대상 기본폴더 없음)"
        if r["date"] != "N":
            where += f"  [{DATE_LABELS[r['date']]}]"
        return cond, where

    def refresh(self, select=None):
        self.tree.delete(*self.tree.get_children())
        for i, r in enumerate(self.rules):
            cond, where = self.summary(r)
            self.tree.insert("", "end", iid=str(i), values=(i + 1, r["name"], cond, where))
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
        self.f_dest.set(r["dest"])
        self.f_date.set(r["date"])
        self.loading = False
        self.set_dirty(False)
        self.form_msg.config(text="미분류는 이동 위치와 날짜 폴더만 바꿀 수 있어요." if fb else "")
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
                        self.f_date.get() or "N")

    def update_example(self):
        r = self.form_rule()
        dst = self.dst.get().strip()
        name = r["name"] or "규칙명"
        self.dest_hint.config(text=f"비우면 {os.path.join(dst, name)}" if dst else "비우면 대상 기본폴더/규칙명")
        if not r["dest"] and not dst:
            self.example.config(text="대상 기본폴더를 먼저 지정하세요.")
            return
        r["name"] = name
        self.example.config(text=os.path.join(target_folder(r, dst, datetime.datetime.now()), "파일명.pdf"))

    def rule_error(self, r, i):
        fb = i >= 0 and self.rules[i]["name"] == FALLBACK
        if fb:
            r.update(name=FALLBACK, keywords=[], exts=[])
        else:
            err = name_error(r["name"])
            if err:
                return err
            if r["name"] == FALLBACK or any(j != i and x["name"] == r["name"] for j, x in enumerate(self.rules)):
                return "같은 이름의 규칙이 있어요."
            if not r["keywords"] and not r["exts"]:
                return "키워드나 확장자 중 하나는 입력해 주세요."
        if r["dest"] and not os.path.isabs(r["dest"]):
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

    # ---------- 실행 ----------
    def show(self, rows):
        self.result.delete(*self.result.get_children())
        for row in rows:
            self.result.insert("", "end", values=row)

    def row(self, rule, path, folder, state):
        return (rule, os.path.basename(path), os.path.dirname(path), folder, state)

    def prepare(self):
        if self.busy or not self.confirm_leave():
            return None
        self.save()
        err = check_settings(self.data)
        if err:
            messagebox.showwarning("확인", err)
            return None
        plan, problems = make_plan(self.data)
        if problems:
            messagebox.showwarning("읽지 못한 항목", "\n".join(problems[:20]))
        return plan

    def preview(self):
        plan = self.prepare()
        if plan is None:
            return
        self.show([self.row(r, p, f, "예정") for r, p, f in plan])
        self.status.config(text=f"이동 예정 {len(plan)}개")

    def run(self):
        plan = self.prepare()
        if plan is None:
            return
        if not plan:
            self.show([])
            self.status.config(text="옮길 파일이 없어요")
            return
        if not messagebox.askyesno("실행", f"{len(plan)}개를 실제로 옮길까요?"):
            return
        self.set_busy(True)
        self.show([])
        total = self.total = len(plan)
        self.status.config(text=f"옮기는 중... 0 / {total}")

        def work():
            try:
                results, log, log_err = execute(plan, lambda row: self.q.put(("row", row)))
                self.q.put(("done", results, log, log_err, total))
            except Exception as e:
                self.q.put(("error", str(e)))

        threading.Thread(target=work, daemon=True).start()
        self.root.after(100, self.poll)

    def poll(self):
        try:
            while True:
                msg = self.q.get_nowait()
                if msg[0] == "row":
                    self.result.insert("", "end", values=self.row(*msg[1]))
                    n = len(self.result.get_children())
                    self.result.see(self.result.get_children()[-1])
                    self.status.config(text=f"옮기는 중... {n} / {self.total}")
                elif msg[0] == "done":
                    _, results, log, log_err, total = msg
                    ok = sum(1 for r in results if r[3] == "완료")
                    text = f"완료 {ok} / 전체 {total}"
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
        for w in (self.b_preview, self.b_run):
            w.config(state="disabled" if b else "normal")

    def open_logs(self):
        os.makedirs(LOGDIR, exist_ok=True)
        if sys.platform.startswith("win"):
            os.startfile(LOGDIR)
        else:
            os.system(f'{"open" if sys.platform == "darwin" else "xdg-open"} "{LOGDIR}"')

    def on_close(self):
        if self.busy and not messagebox.askyesno("닫기", "아직 옮기는 중이에요. 그래도 닫을까요?"):
            return
        if not self.confirm_leave():
            return
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()

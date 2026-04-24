from __future__ import annotations

import html
import json
import queue
import re
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

import requests
import yaml
from PIL import Image, ImageOps, ImageTk

from .roll_api import AnalyzerClient
from .rules import roll_seeds, rules_template, serialise_roll_matches


def _project_root() -> Path:
    if getattr(sys, "frozen", False):
        bundled_root = getattr(sys, "_MEIPASS", None)
        if bundled_root:
            return Path(bundled_root)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


PROJECT_ROOT = _project_root()
LOCALE_ZH_PATH = PROJECT_ROOT / "locale-zh-messages.js"
BACKGROUND_IMAGE_PATH = PROJECT_ROOT / "assets" / "background.jpg"
CARDS_PAGE_URL = "https://sts.gg/v2/cards"

CHARACTERS = [
    ("ironclad", "铁甲战士"),
    ("silent", "沉默猎手"),
    ("defect", "故障体"),
    ("necrobinder", "死灵缚者"),
    ("regent", "摄政者"),
]

BOSS_OPTIONS = [
    ("", "不限"),
    ("LagavulinMatriarchBoss", "拉加维林族母"),
    ("SoulFyshBoss", "灵魂异鱼"),
    ("WaterfallGiantBoss", "瀑布巨兽"),
    ("CeremonialBeastBoss", "仪式巨兽"),
]

ANCIENT_OPTIONS = [
    ("", "不限"),
    ("Neow", "Neow"),
]

EVENT_OPTIONS = [
    ("TeaMaster", "茶艺大师"),
    ("StoneOfAllTime", "万古之石"),
    ("DoorsOfLightAndDark", "光暗之门"),
    ("TheFutureOfPotions", "药水的未来"),
    ("TheLanternKey", "提灯钥匙"),
    ("RoundTeaParty", "圆桌茶会"),
    ("WelcomeToWongos", "欢迎来到翁戈商店"),
    ("TabletOfTruth", "真理石碑"),
    ("SapphireSeed", "蓝宝石种子"),
    ("LostWisp", "迷失鬼火"),
    ("RanwidTheElder", "兰维德长者"),
    ("Trial", "审判"),
    ("Wellspring", "泉眼"),
    ("WhisperingHollow", "低语空谷"),
]

PATH_NODE_OPTIONS = [
    ("Monster", "普通怪"),
    ("Elite", "精英怪"),
    ("Shop", "商店"),
    ("Event", "事件"),
    ("RestSite", "休息点"),
    ("Treasure", "宝箱"),
    ("Unknown", "问号"),
]

CHARACTER_KEYS = [key for key, _ in CHARACTERS]
CHARACTER_LABEL_TO_KEY = {label: key for key, label in CHARACTERS}
CHARACTER_KEY_TO_LABEL = {key: label for key, label in CHARACTERS}


def _load_card_title_map(locale_path: Path) -> dict[str, str]:
    text = locale_path.read_text(encoding="utf-8")
    match = re.search(r"const e=JSON\.parse\('(.*?)'\),t=JSON\.parse", text, re.S)
    if not match:
        raise RuntimeError("无法从 locale-zh-messages.js 解析中文卡牌名称。")

    payload = json.loads(match.group(1))
    return {
        card_id: str(info.get("title", card_id))
        for card_id, info in payload.items()
        if isinstance(info, dict) and info.get("title")
    }


def _load_reward_card_options(locale_path: Path) -> dict[str, list[tuple[str, str]]]:
    title_map = _load_card_title_map(locale_path)
    slug_to_id = {card_id.lower(): card_id for card_id in title_map}

    response = requests.get(CARDS_PAGE_URL, timeout=20)
    response.raise_for_status()
    html_text = response.text

    pattern = re.compile(
        r'<div class="card-composite pool-([a-z]+)[^"]*"[^>]*>'
        r'.*?/images/sts2/cards/([a-z0-9_]+)\.png'
        r'.*?<span class="card-name-text"[^>]*>([^<]+)</span>',
        re.S,
    )

    buckets: dict[str, dict[str, str]] = {key: {} for key in CHARACTER_KEYS}
    for pool, slug, english_title in pattern.findall(html_text):
        if pool not in buckets:
            continue

        card_id = slug_to_id.get(slug)
        if not card_id:
            continue

        buckets[pool].setdefault(card_id, html.unescape(title_map.get(card_id, english_title)))

    return {
        pool: sorted(options.items(), key=lambda item: (item[1], item[0]))
        for pool, options in buckets.items()
    }


class RollToolApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("STS2 Roll Tool")
        self.root.geometry("1220x840")
        self.root.minsize(1080, 760)
        self.root.configure(bg="#140f10")

        self.result_queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.worker: threading.Thread | None = None
        self.style = ttk.Style()
        self.background_source = self._load_background_source()
        self.background_photo: ImageTk.PhotoImage | None = None
        self.background_label: tk.Label | None = None
        self.preview_photo: ImageTk.PhotoImage | None = None
        self.preview_label: tk.Label | None = None

        self.character_var = tk.StringVar(value="defect")
        self.character_display_var = tk.StringVar(value=CHARACTER_KEY_TO_LABEL["defect"])
        self.ascension_var = tk.IntVar(value=7)
        self.attempts_var = tk.IntVar(value=200)
        self.limit_var = tk.IntVar(value=5)
        self.boss_var = tk.StringVar(value="")
        self.ancient_var = tk.StringVar(value="")
        self.fixed_relic_var = tk.StringVar(value="")
        self.reward_card_search_var = tk.StringVar(value="")
        self.min_elites_var = tk.IntVar(value=0)
        self.max_elites_var = tk.StringVar(value="0")
        self.min_shops_var = tk.IntVar(value=0)
        self.min_unknowns_var = tk.IntVar(value=0)
        self.min_events_var = tk.IntVar(value=0)
        self.min_rests_var = tk.IntVar(value=0)

        self.path_include_vars = {key: tk.BooleanVar(value=False) for key, _ in PATH_NODE_OPTIONS}
        self.act_event_listboxes: dict[int, tk.Listbox] = {}
        self.reward_card_listbox: tk.Listbox | None = None
        self.reward_card_display_to_id: dict[str, str] = {}

        try:
            self.reward_card_options = _load_reward_card_options(LOCALE_ZH_PATH)
            self.reward_card_load_error: str | None = None
        except Exception as exc:  # noqa: BLE001
            self.reward_card_options = {key: [] for key in CHARACTER_KEYS}
            self.reward_card_load_error = str(exc)

        self._build_ui()
        self._refresh_reward_card_listbox()
        self.root.bind("<Configure>", self._on_root_resize)
        self._update_background_image()
        self.root.after(200, self._poll_queue)

    def _load_background_source(self) -> Image.Image | None:
        if not BACKGROUND_IMAGE_PATH.exists():
            return None
        return Image.open(BACKGROUND_IMAGE_PATH).convert("RGBA")

    def _configure_styles(self) -> None:
        self.style.theme_use("clam")
        self.style.configure(".", font=("Microsoft YaHei UI", 10))
        self.style.configure("App.TFrame", background="#1b1416")
        self.style.configure("Panel.TFrame", background="#211719")
        self.style.configure("Hero.TFrame", background="#f5ebdf")
        self.style.configure(
            "HeroSubtitle.TLabel",
            background="#f1e5d8",
            foreground="#755347",
            font=("Microsoft YaHei UI", 10),
        )
        self.style.configure(
            "Section.TLabel",
            background="#211719",
            foreground="#f8ead7",
            font=("Microsoft YaHei UI", 12, "bold"),
        )
        self.style.configure("Panel.TLabel", background="#211719", foreground="#f8ead7")
        self.style.configure("Panel.TCheckbutton", background="#211719", foreground="#f8ead7")
        self.style.map("Panel.TCheckbutton", background=[("active", "#211719")])
        self.style.configure("Panel.TButton", padding=(10, 8), font=("Microsoft YaHei UI", 10, "bold"))
        self.style.map(
            "Panel.TButton",
            background=[("active", "#f7d4bb"), ("!disabled", "#ead7c2")],
            foreground=[("!disabled", "#49281e")],
        )
        self.style.configure(
            "Panel.TLabelframe",
            background="#211719",
            foreground="#f8ead7",
            borderwidth=1,
            relief="solid",
        )
        self.style.configure(
            "Panel.TLabelframe.Label",
            background="#211719",
            foreground="#f8ead7",
            font=("Microsoft YaHei UI", 10, "bold"),
        )
        self.style.configure(
            "Panel.TCombobox",
            fieldbackground="#fff8f1",
            background="#ead7c2",
            foreground="#2f1b16",
            arrowcolor="#4a2d24",
        )
        self.style.configure("Panel.TEntry", fieldbackground="#fff8f1", foreground="#2f1b16")
        self.style.configure(
            "Panel.TSpinbox",
            fieldbackground="#fff8f1",
            background="#ead7c2",
            foreground="#2f1b16",
            arrowcolor="#4a2d24",
        )
        self.style.configure(
            "Panel.Vertical.TScrollbar",
            background="#c9ab96",
            troughcolor="#181113",
            arrowcolor="#47281f",
        )

    def _on_root_resize(self, event: tk.Event[tk.Misc]) -> None:
        if event.widget is self.root:
            self._update_background_image()

    def _update_background_image(self) -> None:
        if self.background_label is None:
            return
        if self.background_source is None:
            self.background_label.configure(bg="#140f10")
            return

        width = max(self.root.winfo_width(), 2)
        height = max(self.root.winfo_height(), 2)
        base = Image.new("RGBA", (width, height), (18, 12, 14, 255))
        overlay = Image.new("RGBA", base.size, (20, 12, 15, 10))
        merged = Image.alpha_composite(base, overlay)
        self.background_photo = ImageTk.PhotoImage(merged)
        self.background_label.configure(image=self.background_photo)
        self._update_preview_image()

    def _update_preview_image(self) -> None:
        if self.preview_label is None or self.background_source is None:
            return

        width = max(self.preview_label.winfo_width(), 260)
        height = max(self.preview_label.winfo_height(), 360)
        contained = ImageOps.contain(self.background_source, (width, height), method=Image.Resampling.LANCZOS)
        self.preview_photo = ImageTk.PhotoImage(contained)
        self.preview_label.configure(image=self.preview_photo)

    def _build_ui(self) -> None:
        self._configure_styles()

        self.background_label = tk.Label(self.root, bd=0, highlightthickness=0)
        self.background_label.place(x=0, y=0, relwidth=1, relheight=1)

        container = ttk.Frame(self.root, style="App.TFrame", padding=8)
        container.place(relx=0.5, rely=0.5, anchor="center", relwidth=0.9, relheight=0.82)
        container.columnconfigure(0, weight=1)
        container.rowconfigure(1, weight=1)

        hero = ttk.Frame(container, style="Hero.TFrame", padding=(12, 8))
        hero.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        hero.columnconfigure(0, weight=1)
        ttk.Label(
            hero,
            text="把想要的条件选好，剩下的交给这台小种子雷达。",
            style="HeroSubtitle.TLabel",
        ).grid(row=0, column=0, sticky="w")

        content = ttk.Frame(container, style="App.TFrame")
        content.grid(row=1, column=0, sticky="nsew")
        content.columnconfigure(0, weight=0)
        content.columnconfigure(1, weight=0)
        content.columnconfigure(2, weight=1)
        content.rowconfigure(0, weight=1)

        left_panel = ttk.Frame(content, style="Panel.TFrame", padding=(8, 8, 6, 8))
        left_panel.grid(row=0, column=0, sticky="ns", padx=(0, 6))
        left_panel.rowconfigure(1, weight=1)

        actions = ttk.Frame(left_panel, style="Panel.TFrame")
        actions.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        ttk.Button(actions, text="开始 Roll", command=self.start_roll, style="Panel.TButton").pack(fill=tk.X, pady=(0, 6))
        ttk.Button(actions, text="保存规则", command=self.save_rules, style="Panel.TButton").pack(fill=tk.X, pady=(0, 6))
        ttk.Button(actions, text="加载模板", command=self.load_template, style="Panel.TButton").pack(fill=tk.X)

        form_wrap = ttk.Frame(left_panel, style="Panel.TFrame")
        form_wrap.grid(row=1, column=0, sticky="ns")

        photo_panel = ttk.Frame(content, style="Panel.TFrame", padding=(8, 8, 8, 8))
        photo_panel.grid(row=0, column=1, sticky="ns", padx=(0, 6))
        photo_panel.columnconfigure(0, weight=1)
        photo_panel.rowconfigure(1, weight=1)

        ttk.Label(photo_panel, text="照片", style="Section.TLabel").grid(row=0, column=0, sticky="w")
        self.preview_label = tk.Label(photo_panel, bd=0, highlightthickness=0, bg="#211719")
        self.preview_label.grid(row=1, column=0, sticky="nsew", pady=(8, 0))

        results = ttk.Frame(content, style="Panel.TFrame", padding=(8, 8, 8, 8))
        results.grid(row=0, column=2, sticky="nsew")
        results.columnconfigure(0, weight=1)
        results.rowconfigure(1, weight=1)

        canvas = tk.Canvas(form_wrap, width=260, highlightthickness=0, bd=0, bg="#211719")
        form_scrollbar = ttk.Scrollbar(
            form_wrap,
            orient=tk.VERTICAL,
            command=canvas.yview,
            style="Panel.Vertical.TScrollbar",
        )
        form = ttk.Frame(canvas, style="Panel.TFrame")
        form.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=form, anchor="nw")
        canvas.configure(yscrollcommand=form_scrollbar.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        form_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        ttk.Label(form, text="搜索条件", style="Section.TLabel").pack(anchor="w", pady=(0, 8))

        self._character_row(form)
        self._spin_row(form, "难度 Ascension", self.ascension_var, 0, 10)
        self._spin_row(form, "尝试次数", self.attempts_var, 1, 100000)
        self._spin_row(form, "返回数量", self.limit_var, 1, 1000)
        self._mapped_combo_row(form, "Boss", self.boss_var, BOSS_OPTIONS)
        self._mapped_combo_row(form, "Ancient", self.ancient_var, ANCIENT_OPTIONS)
        self._entry_row(form, "固定遗物包含", self.fixed_relic_var, hint="多个遗物请用英文逗号分隔")
        self._reward_cards_section(form)

        event_frame = ttk.LabelFrame(form, text="事件筛选（按三大层，多选）", style="Panel.TLabelframe")
        event_frame.pack(fill=tk.X, pady=8)
        for act_index in (1, 2, 3):
            row = ttk.Frame(event_frame, style="Panel.TFrame")
            row.pack(fill=tk.X, pady=4)
            ttk.Label(row, text=f"第 {act_index} 大层", style="Panel.TLabel").pack(anchor="w")
            listbox = tk.Listbox(
                row,
                selectmode=tk.MULTIPLE,
                exportselection=False,
                height=6,
                width=32,
                bg="#fff8f1",
                fg="#2f1b16",
                selectbackground="#845a4d",
                selectforeground="#fff8f1",
                highlightthickness=0,
                bd=0,
            )
            for _, display in EVENT_OPTIONS:
                listbox.insert(tk.END, display)
            listbox.pack(fill=tk.X)
            self.act_event_listboxes[act_index] = listbox

        path_frame = ttk.LabelFrame(form, text="路线必须包含", style="Panel.TLabelframe")
        path_frame.pack(fill=tk.X, pady=8)
        for key, label in PATH_NODE_OPTIONS:
            ttk.Checkbutton(
                path_frame,
                text=label,
                variable=self.path_include_vars[key],
                style="Panel.TCheckbutton",
            ).pack(anchor="w")

        self._spin_row(form, "最少精英数", self.min_elites_var, 0, 20)
        self._entry_row(form, "最多精英数", self.max_elites_var, hint="留空表示不限")
        self._spin_row(form, "最少商店数", self.min_shops_var, 0, 20)
        self._spin_row(form, "最少问号数", self.min_unknowns_var, 0, 20)
        self._spin_row(form, "最少事件数", self.min_events_var, 0, 20)
        self._spin_row(form, "最少休息点", self.min_rests_var, 0, 20)

        ttk.Label(results, text="种子结果", style="Section.TLabel").grid(row=0, column=0, sticky="w")

        self.output = tk.Text(
            results,
            wrap=tk.WORD,
            font=("Consolas", 11),
            bg="#fff8f1",
            fg="#2f1b16",
            insertbackground="#2f1b16",
            relief=tk.FLAT,
            padx=12,
            pady=12,
        )
        self.output.grid(row=1, column=0, sticky="nsew", pady=(8, 0))

        scrollbar = ttk.Scrollbar(
            results,
            orient=tk.VERTICAL,
            command=self.output.yview,
            style="Panel.Vertical.TScrollbar",
        )
        scrollbar.grid(row=1, column=1, sticky="ns", pady=(8, 0))
        self.output.configure(yscrollcommand=scrollbar.set)

        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(results, textvariable=self.status_var, style="Panel.TLabel").grid(row=2, column=0, sticky="w", pady=(8, 0))

        hint = (
            "常用示例：角色 = 故障体，难度 = 7，最少精英数 = 0，最多精英数 = 0。\n"
            "奖励卡和事件都支持多选；事件按整局三大层分别筛。"
        )
        ttk.Label(results, text=hint, justify=tk.LEFT, style="Panel.TLabel").grid(row=3, column=0, sticky="w", pady=(8, 0))

        if self.reward_card_load_error:
            self.status_var.set(f"卡牌选项加载失败：{self.reward_card_load_error}")

    def _character_row(self, parent: ttk.Frame) -> None:
        frame = ttk.Frame(parent, style="Panel.TFrame")
        frame.pack(fill=tk.X, pady=4)
        ttk.Label(frame, text="角色", style="Panel.TLabel").pack(anchor="w")
        combo = ttk.Combobox(
            frame,
            textvariable=self.character_display_var,
            values=[label for _, label in CHARACTERS],
            state="readonly",
            width=33,
            style="Panel.TCombobox",
        )
        combo.pack(fill=tk.X)
        combo.bind("<<ComboboxSelected>>", self._on_character_selected)

    def _reward_cards_section(self, parent: ttk.Frame) -> None:
        frame = ttk.LabelFrame(parent, text="奖励卡包含（按当前角色，多选）", style="Panel.TLabelframe")
        frame.pack(fill=tk.X, pady=8)

        ttk.Label(frame, text="搜索奖励卡", style="Panel.TLabel").pack(anchor="w")
        search_entry = ttk.Entry(frame, textvariable=self.reward_card_search_var, width=36, style="Panel.TEntry")
        search_entry.pack(fill=tk.X, pady=(0, 6))
        self.reward_card_search_var.trace_add("write", self._on_reward_card_search_changed)

        self.reward_card_listbox = tk.Listbox(
            frame,
            selectmode=tk.MULTIPLE,
            exportselection=False,
            height=12,
            width=32,
            bg="#fff8f1",
            fg="#2f1b16",
            selectbackground="#845a4d",
            selectforeground="#fff8f1",
            highlightthickness=0,
            bd=0,
        )
        self.reward_card_listbox.pack(fill=tk.X)
        ttk.Label(frame, text="先选角色，再在下方多选卡牌。", style="Panel.TLabel").pack(anchor="w", pady=(4, 0))

    def _entry_row(
        self,
        parent: ttk.Frame,
        label: str,
        variable: tk.Variable,
        *,
        hint: str = "",
    ) -> None:
        frame = ttk.Frame(parent, style="Panel.TFrame")
        frame.pack(fill=tk.X, pady=4)
        ttk.Label(frame, text=label, style="Panel.TLabel").pack(anchor="w")
        ttk.Entry(frame, textvariable=variable, width=36, style="Panel.TEntry").pack(fill=tk.X)
        if hint:
            ttk.Label(frame, text=hint, style="Panel.TLabel").pack(anchor="w")

    def _spin_row(self, parent: ttk.Frame, label: str, variable: tk.Variable, start: int, end: int) -> None:
        frame = ttk.Frame(parent, style="Panel.TFrame")
        frame.pack(fill=tk.X, pady=4)
        ttk.Label(frame, text=label, style="Panel.TLabel").pack(anchor="w")
        ttk.Spinbox(frame, textvariable=variable, from_=start, to=end, width=12, style="Panel.TSpinbox").pack(anchor="w")

    def _mapped_combo_row(
        self,
        parent: ttk.Frame,
        label: str,
        variable: tk.Variable,
        options: list[tuple[str, str]],
    ) -> None:
        frame = ttk.Frame(parent, style="Panel.TFrame")
        frame.pack(fill=tk.X, pady=4)
        ttk.Label(frame, text=label, style="Panel.TLabel").pack(anchor="w")
        display_values = [display for _, display in options]
        combo = ttk.Combobox(frame, values=display_values, state="readonly", width=33, style="Panel.TCombobox")
        combo.pack(fill=tk.X)
        reverse_map = {display: value for value, display in options}
        value_to_display = {value: display for value, display in options}
        combo.set(value_to_display.get(variable.get(), display_values[0]))

        def on_select(_event: object) -> None:
            variable.set(reverse_map.get(combo.get(), ""))

        combo.bind("<<ComboboxSelected>>", on_select)

    def _on_character_selected(self, _event: object | None = None) -> None:
        selected_label = self.character_display_var.get()
        self.character_var.set(CHARACTER_LABEL_TO_KEY.get(selected_label, "defect"))
        self._refresh_reward_card_listbox()

    def _on_reward_card_search_changed(self, *_args: object) -> None:
        self._refresh_reward_card_listbox()

    def _refresh_reward_card_listbox(self) -> None:
        if self.reward_card_listbox is None:
            return

        selected_ids = set(self._selected_reward_card_ids())
        character = self.character_var.get()
        query = self.reward_card_search_var.get().strip().lower()
        options = self.reward_card_options.get(character, [])

        self.reward_card_display_to_id = {}
        self.reward_card_listbox.delete(0, tk.END)

        for card_id, title in options:
            if query and query not in title.lower() and query not in card_id.lower():
                continue
            display = title
            self.reward_card_display_to_id[display] = card_id
            self.reward_card_listbox.insert(tk.END, display)
            if card_id in selected_ids:
                index = self.reward_card_listbox.size() - 1
                self.reward_card_listbox.selection_set(index)

    def _selected_reward_card_ids(self) -> list[str]:
        if self.reward_card_listbox is None:
            return []
        selected: list[str] = []
        for index in self.reward_card_listbox.curselection():
            display = self.reward_card_listbox.get(index)
            card_id = self.reward_card_display_to_id.get(display)
            if card_id:
                selected.append(card_id)
        return selected

    def build_rules(self) -> dict[str, Any]:
        max_elites_raw = self.max_elites_var.get().strip()
        max_elites = int(max_elites_raw) if max_elites_raw else None

        event_display_to_id = {display: value for value, display in EVENT_OPTIONS}
        events_by_act: dict[str, list[str]] = {}
        for act_index, listbox in self.act_event_listboxes.items():
            selected_ids = [event_display_to_id[listbox.get(index)] for index in listbox.curselection()]
            if selected_ids:
                events_by_act[str(act_index)] = selected_ids

        return {
            "search": {
                "character": self.character_var.get(),
                "ascension": int(self.ascension_var.get()),
                "act": 1,
                "attempts": int(self.attempts_var.get()),
                "limit": int(self.limit_var.get()),
            },
            "filters": {
                "boss_any_of": self._single_or_empty(self.boss_var.get()),
                "ancient_any_of": self._single_or_empty(self.ancient_var.get()),
                "events_by_act": events_by_act,
                "fixed_relic_any_of": self._split_csv(self.fixed_relic_var.get()),
                "path": {
                    "must_include": [name for name, var in self.path_include_vars.items() if var.get()],
                    "min_elites": int(self.min_elites_var.get()),
                    "max_elites": max_elites,
                    "min_shops": int(self.min_shops_var.get()),
                    "min_unknowns": int(self.min_unknowns_var.get()),
                    "min_events": int(self.min_events_var.get()),
                    "min_rests": int(self.min_rests_var.get()),
                    "reward_any_card": self._selected_reward_card_ids(),
                },
            },
        }

    def start_roll(self) -> None:
        if self.worker and self.worker.is_alive():
            messagebox.showinfo("正在运行", "当前已经有一个搜索任务在运行。")
            return

        try:
            rules = self.build_rules()
        except ValueError as exc:
            messagebox.showerror("输入错误", str(exc))
            return

        self.output.delete("1.0", tk.END)
        self.status_var.set("搜索中...")
        self.worker = threading.Thread(target=self._run_roll, args=(rules,), daemon=True)
        self.worker.start()

    def _run_roll(self, rules: dict[str, Any]) -> None:
        try:
            client = AnalyzerClient.create()
            matches = roll_seeds(client, rules)
            payload = serialise_roll_matches(matches)
            self.result_queue.put(("success", payload))
        except Exception as exc:  # noqa: BLE001
            self.result_queue.put(("error", str(exc)))

    def _poll_queue(self) -> None:
        try:
            kind, payload = self.result_queue.get_nowait()
        except queue.Empty:
            self.root.after(200, self._poll_queue)
            return

        if kind == "success":
            self.status_var.set(f"完成，找到 {len(payload)} 个种子")
            self.output.insert(tk.END, "\n".join(payload))
        else:
            self.status_var.set("搜索失败")
            messagebox.showerror("搜索失败", str(payload))

        self.root.after(200, self._poll_queue)

    def save_rules(self) -> None:
        try:
            rules = self.build_rules()
        except ValueError as exc:
            messagebox.showerror("输入错误", str(exc))
            return

        path = filedialog.asksaveasfilename(
            title="保存规则",
            defaultextension=".yaml",
            filetypes=[("YAML", "*.yaml"), ("All files", "*.*")],
        )
        if not path:
            return
        with open(path, "w", encoding="utf-8") as handle:
            yaml.safe_dump(rules, handle, sort_keys=False, allow_unicode=True)
        self.status_var.set(f"规则已保存到 {path}")

    def load_template(self) -> None:
        self.output.delete("1.0", tk.END)
        self.output.insert(tk.END, rules_template())
        self.status_var.set("已将模板加载到右侧结果区")

    @staticmethod
    def _split_csv(value: str) -> list[str]:
        return [item.strip() for item in value.split(",") if item.strip()]

    @staticmethod
    def _single_or_empty(value: str) -> list[str]:
        clean = value.strip()
        return [clean] if clean else []


def main() -> None:
    root = tk.Tk()
    app = RollToolApp(root)
    app.status_var.set("就绪" if not app.reward_card_load_error else app.status_var.get())
    root.mainloop()


if __name__ == "__main__":
    main()

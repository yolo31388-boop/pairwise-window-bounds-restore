"""窗口位置持久化与越界恢复。

六个修复点：
- 位置按可见区域校验：``wbd_visible_check``
- 尺寸按缩放比例归档：``wbd_scale_archive``
- 状态按最大化标记：``wbd_maximized_flag``
- 配置按范围夹取：``wbd_config_clamp``
- 启动按正常态兜底：``wbd_normal_fallback``
- 恢复按显示器枚举：``wbd_monitor_enum``
"""

from __future__ import annotations

import copy
import json
import os

# ---------------------------------------------------------------------------
# 常量与数据模型
# ---------------------------------------------------------------------------

MIN_WIDTH, MAX_WIDTH = 160, 7680
MIN_HEIGHT, MAX_HEIGHT = 120, 4320
MIN_SCALE, MAX_SCALE = 0.5, 4.0
# 恢复后窗口至少要有这么多像素落在可见区域内，否则视为越界
MIN_VISIBLE_PX = 100

STATES = ("normal", "maximized", "minimized")

DEFAULT_RECORD = {
    "x": 100,
    "y": 100,
    "width": 800,
    "height": 600,
    "state": "normal",
    "scale": 1.0,
    "maximized": False,
    "monitor": 0,
}

# 默认显示器布局：主屏 1920x1080 @ (0,0)，缩放 1.0
DEFAULT_MONITORS = [
    {"id": 0, "x": 0, "y": 0, "width": 1920, "height": 1080, "scale": 1.0},
]


def _as_record(value):
    """把任意输入规整为完整记录；非字典输入回退到默认记录。"""
    record = copy.deepcopy(DEFAULT_RECORD)
    if isinstance(value, dict):
        for key in DEFAULT_RECORD:
            if key in value:
                record[key] = value[key]
    return record


def _as_monitors(monitors):
    if isinstance(monitors, (list, tuple)) and monitors:
        return [dict(m) for m in monitors if isinstance(m, dict)] or list(DEFAULT_MONITORS)
    return copy.deepcopy(DEFAULT_MONITORS)


def _clamp(value, lo, hi):
    try:
        value = float(value)
    except (TypeError, ValueError):
        value = lo
    return max(lo, min(hi, value))


# ---------------------------------------------------------------------------
# 修复点 1：位置按可见区域校验
# ---------------------------------------------------------------------------

def wbd_visible_check(record=None, monitors=None):
    """校验窗口位置，保证恢复后窗口在任一显示器的可见区域内。

    副屏拔掉后记录的坐标可能落在所有显示器之外；此时把窗口
    移回主屏，并保证至少 MIN_VISIBLE_PX 的可见重叠。
    """
    record = _as_record(record)
    monitors = _as_monitors(monitors)

    def visible_on(m):
        left = max(record["x"], m["x"])
        top = max(record["y"], m["y"])
        right = min(record["x"] + record["width"], m["x"] + m["width"])
        bottom = min(record["y"] + record["height"], m["y"] + m["height"])
        return max(0, right - left), max(0, bottom - top)

    for m in monitors:
        vw, vh = visible_on(m)
        if vw >= MIN_VISIBLE_PX and vh >= MIN_VISIBLE_PX:
            record["monitor"] = m.get("id", 0)
            return record

    # 完全越界：落回主屏左上角安全位置
    primary = monitors[0]
    record["x"] = primary["x"] + 50
    record["y"] = primary["y"] + 50
    record["width"] = min(record["width"], primary["width"] - 100)
    record["height"] = min(record["height"], primary["height"] - 100)
    record["monitor"] = primary.get("id", 0)
    return record


# ---------------------------------------------------------------------------
# 修复点 2：尺寸按缩放比例归档
# ---------------------------------------------------------------------------

def wbd_scale_archive(record=None, scale=None):
    """归档时把尺寸归一化到 scale=1.0 的逻辑像素，并记录当时缩放比。

    多显示器缩放不一致时，直接存物理像素会在另一台显示器上
    按错误缩放读出导致尺寸翻倍；统一存逻辑像素即可避免。
    """
    record = _as_record(record)
    if scale is None:
        scale = record.get("scale", 1.0)
    scale = _clamp(scale, MIN_SCALE, MAX_SCALE)
    record["width"] = int(round(record["width"] / scale))
    record["height"] = int(round(record["height"] / scale))
    record["scale"] = scale
    return record


# ---------------------------------------------------------------------------
# 修复点 3：状态按最大化标记
# ---------------------------------------------------------------------------

def wbd_maximized_flag(record=None):
    """最大化关闭时记录 maximized 标记，并保留还原用的普通尺寸。

    否则重启后窗口以普通尺寸出现且丢失最大化状态。
    """
    record = _as_record(record)
    if record.get("state") == "maximized":
        record["maximized"] = True
        record["state"] = "normal"  # 存档的几何始终是还原态几何
    else:
        record["maximized"] = bool(record.get("maximized", False))
    return record


# ---------------------------------------------------------------------------
# 修复点 4：配置按范围夹取
# ---------------------------------------------------------------------------

def wbd_config_clamp(record=None):
    """把配置里的数值夹取到合法范围，负尺寸等脏数据不再导致创建失败。"""
    record = _as_record(record)
    record["width"] = int(_clamp(record["width"], MIN_WIDTH, MAX_WIDTH))
    record["height"] = int(_clamp(record["height"], MIN_HEIGHT, MAX_HEIGHT))
    record["scale"] = _clamp(record.get("scale", 1.0), MIN_SCALE, MAX_SCALE)
    record["x"] = int(_clamp(record["x"], -16384, 16384))
    record["y"] = int(_clamp(record["y"], -16384, 16384))
    if record.get("state") not in STATES:
        record["state"] = "normal"
    record["maximized"] = bool(record.get("maximized", False))
    return record


# ---------------------------------------------------------------------------
# 修复点 5：启动按正常态兜底
# ---------------------------------------------------------------------------

def wbd_normal_fallback(record=None):
    """启动恢复时兜底为正常态：最小化/未知状态一律以 normal 显示。

    避免窗口以最小化启动，用户误以为程序没起来。
    """
    record = _as_record(record)
    if record.get("maximized"):
        record["state"] = "maximized"
    elif record.get("state") != "normal":
        record["state"] = "normal"
    return record


# ---------------------------------------------------------------------------
# 修复点 6：恢复按显示器枚举
# ---------------------------------------------------------------------------

def wbd_monitor_enum(record=None, monitors=None):
    """枚举当前显示器，找到窗口中心所在的显示器；找不到则回退主屏。"""
    record = _as_record(record)
    monitors = _as_monitors(monitors)
    cx = record["x"] + record["width"] // 2
    cy = record["y"] + record["height"] // 2
    for m in monitors:
        if (m["x"] <= cx < m["x"] + m["width"]
                and m["y"] <= cy < m["y"] + m["height"]):
            record["monitor"] = m.get("id", 0)
            return record
    record["monitor"] = monitors[0].get("id", 0)
    return record


# ---------------------------------------------------------------------------
# 管线函数
# ---------------------------------------------------------------------------

def load_winbounds(source=None):
    """从 JSON 文件路径或字典加载窗口记录；任何失败都回退默认记录。"""
    if isinstance(source, dict):
        return _as_record(source)
    if isinstance(source, str) and os.path.isfile(source):
        try:
            with open(source, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                return _as_record(data)
        except (OSError, ValueError):
            pass
    return _as_record(None)


def build_winbounds(record=None, monitors=None):
    """完整构建：夹取 -> 最大化标记 -> 缩放归档 -> 显示器枚举 -> 可见校验。"""
    record = wbd_config_clamp(record)
    record = wbd_maximized_flag(record)
    record = wbd_scale_archive(record)
    record = wbd_monitor_enum(record, monitors)
    record = wbd_visible_check(record, monitors)
    return record


def render_winbounds(record=None):
    """把记录渲染为人类可读的摘要字符串。"""
    record = _as_record(record)
    state = "maximized" if record.get("maximized") else record.get("state", "normal")
    return (
        f"window {record['width']}x{record['height']} "
        f"@ ({record['x']},{record['y']}) "
        f"state={state} scale={record.get('scale', 1.0)} "
        f"monitor={record.get('monitor', 0)}"
    )


def validate_winbounds(record=None):
    """校验记录合法性，返回 {"ok": bool, "problems": [...]} 报告。"""
    problems = []
    if not isinstance(record, dict):
        problems.append("record is not a dict")
        return {"ok": False, "problems": problems}
    if not (MIN_WIDTH <= record.get("width", 0) <= MAX_WIDTH):
        problems.append("width out of range")
    if not (MIN_HEIGHT <= record.get("height", 0) <= MAX_HEIGHT):
        problems.append("height out of range")
    if record.get("state", "normal") not in STATES:
        problems.append("unknown state")
    scale = record.get("scale", 1.0)
    if not (MIN_SCALE <= scale <= MAX_SCALE):
        problems.append("scale out of range")
    return {"ok": not problems, "problems": problems}


def metrics_winbounds(record=None):
    """计算记录的几何指标。"""
    record = _as_record(record)
    w, h = record["width"], record["height"]
    return {
        "area": w * h,
        "aspect": round(w / h, 4) if h else 0.0,
        "perimeter": 2 * (w + h),
        "maximized": bool(record.get("maximized", False)),
    }


def audit_winbounds(record=None, monitors=None):
    """对记录跑一遍完整修复管线，报告每个环节是否产生了修正。"""
    before = _as_record(record)
    after = build_winbounds(before, monitors)
    changes = {
        key: {"from": before.get(key), "to": after.get(key)}
        for key in after
        if before.get(key) != after.get(key)
    }
    return {"changed": bool(changes), "changes": changes, "record": after}


def fallback_winbounds(record=None):
    """返回一个保证安全可用的兜底记录。"""
    record = wbd_config_clamp(record)
    record = wbd_normal_fallback(record)
    record = wbd_visible_check(record)
    return record


def determinism_winbounds(record=None):
    """同一输入构建两次必须一致；返回规范 JSON（键排序）作为指纹。"""
    first = build_winbounds(record)
    second = build_winbounds(record)
    canonical = json.dumps(first, sort_keys=True, ensure_ascii=False)
    if first != second:
        raise AssertionError("build_winbounds is not deterministic")
    return canonical


def replay_winbounds(events=None):
    """按顺序回放一批历史记录/事件，输出最终恢复后的记录。"""
    if not isinstance(events, (list, tuple)) or not events:
        return fallback_winbounds(None)
    record = None
    for event in events:
        if isinstance(event, dict):
            record = event
    return fallback_winbounds(record)

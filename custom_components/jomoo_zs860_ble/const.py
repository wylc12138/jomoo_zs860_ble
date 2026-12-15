"""jomoo_zs860_ble 常量定义."""

from __future__ import annotations

import logging

DOMAIN = "jomoo_zs860_ble"

CONF_ADDRESS = "address"

# 九牧 ZS860 默认 MAC（可在配置流程中修改）
DEFAULT_ADDRESS = "A4:C1:38:E4:5D:CC"

# ---- 连接策略（三选一，可在 HA 页面用「连接模式」下拉即时切换）----
CONF_CONN_MODE = "conn_mode"
CONF_IDLE_TIMEOUT = "idle_timeout"
CONF_AUTO_CONNECT = "auto_connect_on_startup"
CONF_SCHEDULES = "schedules"

# 模式值（存到 entry.options 的原始值）
CONN_MODE_TIMEOUT = "timeout"    # 空闲自动断开
CONN_MODE_ALWAYS = "always"      # 保持常连，断开自动重连（默认）
CONN_MODE_SCHEDULE = "schedule"  # 定时连接（指定时间段内常连）
CONN_MODES = (CONN_MODE_TIMEOUT, CONN_MODE_ALWAYS, CONN_MODE_SCHEDULE)

# 模式中文标签（下拉框显示用，与项目其它实体保持中文一致）
CONN_MODE_TIMEOUT_LABEL = "空闲自动断开"
CONN_MODE_ALWAYS_LABEL = "保持常连"
CONN_MODE_SCHEDULE_LABEL = "定时连接"
CONN_MODE_LABELS = (
    CONN_MODE_TIMEOUT_LABEL,
    CONN_MODE_ALWAYS_LABEL,
    CONN_MODE_SCHEDULE_LABEL,
)
CONN_MODE_BY_LABEL = {
    CONN_MODE_TIMEOUT_LABEL: CONN_MODE_TIMEOUT,
    CONN_MODE_ALWAYS_LABEL: CONN_MODE_ALWAYS,
    CONN_MODE_SCHEDULE_LABEL: CONN_MODE_SCHEDULE,
}
CONN_MODE_LABEL_BY_MODE = {
    CONN_MODE_TIMEOUT: CONN_MODE_TIMEOUT_LABEL,
    CONN_MODE_ALWAYS: CONN_MODE_ALWAYS_LABEL,
    CONN_MODE_SCHEDULE: CONN_MODE_SCHEDULE_LABEL,
}

# 空闲自动断开（timeout 模式）的默认/最小/最大秒数，可在页面用「空闲断开秒数」调整
DEFAULT_IDLE_TIMEOUT = 90
MIN_IDLE_TIMEOUT = 15
MAX_IDLE_TIMEOUT = 3600

# 自动重连退避间隔（秒），依次递增、封顶最后一个值
RECONNECT_DELAYS = (5, 10, 30, 60)

# 等待状态上报的超时时间（秒）。弱信号下每次查询都拖满会显著拉长整体耗时，
# 用较短超时让「连不上时快速失败」而不是每次卡 2s+1s+2s。
STATE_TIMEOUT = 1.5

# 断电重启后“恢复默认值”功能用到的配置项（在集成“选项”页设置）
# 座温/水温 0~5（6 档）、风温 0~4（5 档）、风速 1~5（5 档）
CONF_DEFAULTS = "defaults"
CONF_SEAT_TEMP = "seat_temp"
CONF_WATER_TEMP = "water_temp"
CONF_AIR_TEMP = "air_temp"
CONF_WIND_SPEED = "wind_speed"

# 配置里可设置的默认档位项及其默认值（存档位文字，与选项下拉框一致）
DEFAULT_LEVELS = {
    CONF_SEAT_TEMP: "标准",   # 座温默认「标准」
    CONF_WATER_TEMP: "标准",  # 水温默认「标准」
    CONF_AIR_TEMP: "标准",    # 风温默认「标准」
    CONF_WIND_SPEED: "1档",   # 风速默认「1档」
}

# 档位「不修改」的哨兵值：恢复默认值时跳过该档位，不覆盖马桶当前档位
LEVEL_KEEP = "不修改"

# 开关默认值配置：key 与 switch.py 的 SwitchDesc.key 一致
# 值为 "on" / "off" / "keep"（不修改，恢复时跳过该开关）
CONF_SWITCHES = "switches"
SWITCH_VALUE_ON = "on"
SWITCH_VALUE_OFF = "off"
SWITCH_VALUE_KEEP = "keep"

# 可配置默认值的开关（key, 显示名），与 switch.py 顺序一致
DEFAULT_SWITCHES: tuple[tuple[str, str], ...] = (
    ("auto_flush", "自动冲刷"),
    ("close_cover_flush", "关盖冲厕"),
    ("auto_cover", "自动翻盖"),
    ("auto_small_flush", "自动小冲"),
    ("foot", "脚感控制"),
    ("auto_temp", "四季温感"),
    ("light_sensor", "智能夜灯"),
    ("atmosphere_light", "氛围灯"),
    ("uv_disinfect", "水路UV杀菌"),
    ("auto_deodorization", "铂金除臭"),
    ("pre_wetting", "预湿润"),
    ("auto_bubble", "落座发泡"),
)

LOGGER = logging.getLogger(__package__)

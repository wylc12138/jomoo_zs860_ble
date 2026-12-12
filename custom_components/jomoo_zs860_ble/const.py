"""jomoo_zs860_ble 常量定义."""

from __future__ import annotations

import logging

DOMAIN = "jomoo_zs860_ble"

CONF_ADDRESS = "address"

# 九牧 ZS860 默认 MAC（可在配置流程中修改）
DEFAULT_ADDRESS = "A4:C1:38:E4:5D:CC"

# 连接保持时长（秒）：每次下发/查询都会重置计时，空闲超时自动断开，把连接让给手机小程序
# 弱信号下重连代价高（每次 establish_connection 可能几十秒），放宽到 180s，
# 减少「断→连」的频繁切换，避免每次手动操作间隔稍长就断、断了又要漫长重连。
IDLE_DISCONNECT_SECONDS = 180

# 等待状态上报的超时时间（秒）。弱信号下每次查询都拖满会显著拉长整体耗时，
# 用较短超时让「连不上时快速失败」而不是每次卡 2s+1s+2s。
STATE_TIMEOUT = 1.5

# 断电重启后“恢复默认值”功能用到的配置项（在集成“选项”页设置）
# 座温/水温/风温档位 0~4（5 档），风速档位 1~5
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

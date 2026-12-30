"""九牧 ZS860 私有 BLE 协议（bleProtocol=0，对应 toilet/ToiletController.js）.

帧格式（下行）:
    F3 F4 <LEN> <BLE_ADDR> <TOILET_ADDR> <CMD> [<SUB> <VAL>...] <SUM> FC
    - 第 0/1 字节固定 F3 F4（0xF3 0xF4 帧头）
    - 第 2 字节 = 帧总长 - 4
    - 第 3 字节 = BLE_ADDRESS = 0x92 (146)
    - 第 4 字节 = 目标地址：TOILET_ADDRESS=0x21 (33) 或 BROAD_ADDRESS=0x00
    - 第 5 字节起 = 功能码 + 参数
    - 最后一字节固定 FC（0xFC 帧尾）
    - 倒数第二字节 = 校验和

校验和（BLEController.calculateChecksum）:
    SUM = sum(byte[2 .. len-3]) & 0xFF    # for (n=2; n<byteLength-2; n++) sum+=byte[n]

GATT（BLEController 基类）:
    主控:  Service 0000FFE0-..., Characteristic 0000FFE1-... (Write + Notify)
    通信:  Service 000000F0-..., Write 0000F001-..., Notify 0000F002-...
"""

from __future__ import annotations

from dataclasses import dataclass

SERVICE_UUID = "0000ffe0-0000-1000-8000-00805f9b34fb"
CHARACTERISTIC_UUID = "0000ffe1-0000-1000-8000-00805f9b34fb"

BLE_ADDRESS = 0x92  # 146
TOILET_ADDRESS = 0x21  # 33
BROAD_ADDRESS = 0x00

# 19 字节命令只保存功能码，必须在查询设备参数后才能构帧。
FUNC_DRY = 4
FUNC_MOVING_WASH = 5
FUNC_AUTO_WOMAN_WASH = 7
FUNC_HIP_WASH = 8
FUNC_DEFECATION_WASH = 10
FUNC_WOMAN_WASH = 11
FUNC_AUTO_HIP_WASH = 12
FUNC_STOP = 0
FUNC_PARA_SETTING = 0x19
FUNC_1F = 0x1F
FUNCTIONS = {
    "flush_large": 14,
    "flush_small": 15,
    "stop": FUNC_STOP,
    "cover_open": 17,  # 只打开盖板，座圈落下
    "cover_close": 16,
    "ring_open": 19,  # 同时打开盖板和座圈
    "ring_close": 17,
    "deodorization": 18,
    "nozzle_clean_on": 9,
    "replace_nozzle_on": 22,
}


# 标准清洗模式功能码及其喷嘴类型（妇洗使用独立喷嘴/水压参数）。
WASH_MODE_FUNCTIONS: dict[str, tuple[int, bool]] = {
    "hip_wash": (FUNC_HIP_WASH, False),
    "woman_wash": (FUNC_WOMAN_WASH, True),
    "defecation_wash": (FUNC_DEFECATION_WASH, False),
    "auto_hip_wash": (FUNC_AUTO_HIP_WASH, False),
    "auto_woman_wash": (FUNC_AUTO_WOMAN_WASH, True),
    "dry": (FUNC_DRY, False),
}

# ZS860 控制器默认值为 6，相关控制器代码还使用 9；源码未给档位名称。
BRUSH_FOAM_TEXT = {6: "6档", 9: "9档"}
BRUSH_FOAM_REVERSE = {label: value for value, label in BRUSH_FOAM_TEXT.items()}


def _checksum(frame: bytes | bytearray) -> int:
    """sum(frame[2 .. len-3]) & 0xFF，对应 BLEController.calculateChecksum.

    JS: for (n=2; n < byteLength-2; n++) sum += byte[n]，即不含最后两个字节（校验+帧尾）。
    """
    return sum(frame[2:-2]) & 0xFF


def _build(toilet_addr: int, cmd: int, *values: int) -> bytes:
    """构造指令帧。values 为功能码之后的参数字节。"""
    frame = bytearray((0xF3, 0xF4, 0, BLE_ADDRESS, toilet_addr, cmd, *values))
    total_len = len(frame) + 2
    frame[2] = total_len - 4
    frame.append(0)  # 校验位占位
    frame.append(0xFC)
    frame[-2] = _checksum(frame)
    return bytes(frame)


def _build_cmd(cmd: int, *values: int) -> bytes:
    """下发到马桶（目标地址 = TOILET_ADDRESS）."""
    return _build(TOILET_ADDRESS, cmd, *values)


def _build_1f(sub: int, val: int) -> bytes:
    """0x1F 系列设置命令：_set1FAction(sub, val) -> [F3 F4 .. 1F sub val .. FC]."""
    return _build_cmd(FUNC_1F, sub, val)


def build_toilet_function(
    cmd: int, state: ToiletState, *, woman_mode: bool = False
) -> bytes:
    """将完整的设备参数编码为动作/设置帧。缺失值和设备上报的 0 必须区分。"""
    position = state.woman_nozzle_position if woman_mode else state.hip_nozzle_position
    pressure = state.woman_water_pressure if woman_mode else state.hip_water_pressure
    if (
        state.water_temp is None
        or state.seat_temp is None
        or state.air_temp is None
        or state.wind_speed is None
        or position is None
        or pressure is None
        or state.wide_wash_level is None
        or state.auto_cover is None
        or state.gesture is None
        or state.auto_flush is None
        or state.night_light is None
        or state.smart_power is None
        or state.light_sensor is None
    ):
        raise ValueError("Incomplete toilet parameters")
    if position > 7 or pressure > 7:
        # FA 妇洗字段占 4 位，下行各只有 3 位，最高位为节电/光感开关。
        raise ValueError("Nozzle position or pressure exceeds the control field")

    b6 = (
        state.water_temp << 4
        | state.auto_cover << 3
        | state.gesture << 2
        | state.auto_flush << 1
        | state.night_light
    )
    b7 = state.smart_power << 7 | position << 4 | state.seat_temp
    b8 = state.light_sensor << 7 | pressure << 4 | state.air_temp
    # byte[10] 保留，byte[12:17] 为自定义清洗时长和用户模式，普通命令不使用。
    return _build_cmd(
        cmd, b6, b7, b8, state.wide_wash_level << 4, 0, state.wind_speed << 4,
        0, 0, 0, 0, 0,
    )


def build_brush_foam_setting(level: int) -> bytes:
    """刷圈发泡档位：setFoamTimeOnBrushRing -> 0x1F sub=32,val=128,档位."""
    if level not in BRUSH_FOAM_TEXT:
        raise ValueError(f"unsupported brush foam level: {level}")
    return _build_cmd(FUNC_1F, 32, 128, level)


# 仅查询和独立的 0x1F 短命令可预先生成。
COMMANDS: dict[str, bytes] = {
    "query_state": _build(BROAD_ADDRESS, 0xE2, 0, 0, 0, 0),
    # 魔力泡（startBubble -> _set1FAction(32,1)）
    "magic_bubble": _build_1f(32, 1),
    # ---- 0x1F 系列开关 ----
    "foot_on": _build_1f(36, 1),       # setAutoFootSensor 开
    "foot_off": _build_1f(36, 2),      # 关
    "close_cover_flush_on": _build_1f(37, 1),   # setAutoCloseCoverWithFlush 开
    "close_cover_flush_off": _build_1f(37, 2),  # 关
    "auto_small_flush_on": _build_1f(37, 4),    # setAutoSmallFlush 开
    "auto_small_flush_off": _build_1f(37, 8),   # 关
    "uv_disinfect_on": _build_1f(33, 64),       # setAutoUvWaterDisinfect 开
    "uv_disinfect_off": _build_1f(33, 32),      # 关
    "atmosphere_light_on": _build_1f(51, 32),   # setAtmosphereLight 开
    "atmosphere_light_off": _build_1f(51, 16),  # 关
    "pre_wetting_on": _build_1f(48, 4),         # setPreWetting 开
    "pre_wetting_off": _build_1f(48, 0),        # 关
    "auto_bubble_on": _build_1f(32, 2),         # setAutoBubble（落座发泡）开
    "auto_bubble_off": _build_1f(32, 4),        # 关
    "self_clean_on": _build_1f(40, 128),
}

# 座温档位（seatTempLevel 0~5，共 6 档），与小程序 seatTempLabels / WaterTempValues 一致
SEAT_TEMP_TEXT = {0: "常温", 1: "最低", 2: "偏低", 3: "标准", 4: "偏高", 5: "最高"}
SEAT_TEMP_OPTIONS = [SEAT_TEMP_TEXT[i] for i in range(6)]
SEAT_TEMP_REVERSE = {v: k for k, v in SEAT_TEMP_TEXT.items()}
# 座温档位对应的实际温度（摄氏度），0=常温（关闭加热）
SEAT_TEMP_VALUES = {0: 0.0, 1: 31.0, 2: 33.0, 3: 35.0, 4: 37.0, 5: 39.0}

# 水温档位（waterTempLevel 0~5，共 6 档），与小程序 WaterTempValues 一致
WATER_TEMP_TEXT = {0: "常温", 1: "最低", 2: "偏低", 3: "标准", 4: "偏高", 5: "最高"}
WATER_TEMP_OPTIONS = [WATER_TEMP_TEXT[i] for i in range(6)]
WATER_TEMP_REVERSE = {v: k for k, v in WATER_TEMP_TEXT.items()}
# 水温档位对应的实际温度（摄氏度），0=常温（关闭加热）
WATER_TEMP_VALUES = {0: 0.0, 1: 32.0, 2: 33.5, 3: 35.0, 4: 36.5, 5: 38.0}

# 风温档位（airTempLevel 0~4，共 5 档；ZS860 maxWindTempLevel=4）
AIR_TEMP_TEXT = {0: "常温", 1: "偏低", 2: "标准", 3: "偏高", 4: "最高"}
AIR_TEMP_OPTIONS = [AIR_TEMP_TEXT[i] for i in range(5)]
AIR_TEMP_REVERSE = {v: k for k, v in AIR_TEMP_TEXT.items()}
# 风温档位对应的实际温度（摄氏度），0=常温（关闭暖风）
AIR_TEMP_VALUES = {0: 0.0, 1: 35.0, 2: 40.0, 3: 45.0, 4: 50.0}

# 风速档位（windSpeedLevel 1~5，共 5 档；数值从 1 开始，对应 DataReplacement.js WindSpeedValues[P-1]）
WIND_SPEED_TEXT = {1: "1档", 2: "2档", 3: "3档", 4: "4档", 5: "5档"}
WIND_SPEED_OPTIONS = [WIND_SPEED_TEXT[i] for i in range(1, 6)]
WIND_SPEED_REVERSE = {v: k for k, v in WIND_SPEED_TEXT.items()}

WORK_STATE_TEXT = {
    0: "待机",
    1: "喷嘴清洁中",
    2: "暖风中",
    3: "臀洗中",
    4: "妇洗中",
    5: "助便洗中",
}
WORK_STATE_OPTIONS = [*WORK_STATE_TEXT.values(), "其他"]


@dataclass
class ToiletState:
    """由上行状态帧解析出的马桶状态（E2/E9/EA/FA 等）.

    frame_cmd 标记本帧来源功能码，供合并时判断哪些字段可信。
    """

    valid: bool = False
    frame_cmd: int = 0
    work_state: int = 0
    brush_foam_level: int | None = None
    work_mode: str | None = None
    work_mode_known: bool = False
    is_auto: bool = False
    moving: bool = False
    on_seat: bool = False
    cover_open: bool = False
    ring_open: bool = False
    cover_running: bool = False
    ring_running: bool = False
    flushing_large: bool = False
    flushing_small: bool = False
    # 只有 E2 和 FA 合起来才覆盖所有需要回写的参数。
    seat_temp: int | None = None
    water_temp: int | None = None
    air_temp: int | None = None
    wind_speed: int | None = None
    hip_nozzle_position: int | None = None
    hip_water_pressure: int | None = None
    woman_nozzle_position: int | None = None
    woman_water_pressure: int | None = None
    wide_wash_level: int | None = None
    night_light: bool | None = None
    gesture: bool | None = None
    light_sensor: bool | None = None
    auto_flush: bool | None = None
    auto_cover: bool | None = None
    smart_power: bool | None = None
    foot_sensor: bool = False
    auto_temp: bool = False
    auto_small_flush: bool = False
    close_cover_flush: bool = False
    self_clean: bool = False
    nozzle_clean: bool = False
    replace_nozzle: bool = False
    pre_wetting: bool = False
    open_loop_bubble: bool = False
    bubble: bool = False
    auto_bubble: bool = False
    atmosphere_light: bool = False
    deodorization: bool = False
    uv_disinfect: bool = False
    filter_insufficient: bool = False
    fault: bool = False

    @property
    def flushing(self) -> bool:
        return self.flushing_large or self.flushing_small

    @property
    def work_text(self) -> str:
        return WORK_STATE_TEXT.get(self.work_state, "其他")

    @property
    def seat_temp_text(self) -> str | None:
        if self.seat_temp is None:
            return None
        return SEAT_TEMP_TEXT.get(self.seat_temp, "未知")

    @property
    def water_temp_text(self) -> str | None:
        if self.water_temp is None:
            return None
        return WATER_TEMP_TEXT.get(self.water_temp, "未知")

    @property
    def air_temp_text(self) -> str | None:
        if self.air_temp is None:
            return None
        return AIR_TEMP_TEXT.get(self.air_temp, "未知")

    @property
    def wind_speed_text(self) -> str | None:
        if self.wind_speed is None:
            return None
        return WIND_SPEED_TEXT.get(self.wind_speed, "未知")


def _bit(byte: int, shift: int) -> bool:
    return bool((byte >> shift) & 0x01)


# 每个字段由哪些帧上报（功能码），供状态合并时判断新帧是否可信覆盖
# 250=FA, 226=E2, 234=EA, 233=E9
FRAME_FIELDS: dict[str, tuple[int, ...]] = {
    "work_state": (233,),
    "work_mode": (233,),
    "work_mode_known": (233,),
    "is_auto": (233,),
    "moving": (233,),
    "on_seat": (233,),
    "cover_open": (233, 234),
    "ring_open": (234,),
    "cover_running": (234,),
    "ring_running": (234,),
    "flushing_large": (250,),
    "flushing_small": (250,),
    "seat_temp": (250, 226),
    "water_temp": (250, 226),
    "air_temp": (250, 226),
    "wind_speed": (250,),
    "hip_nozzle_position": (250, 226),
    "hip_water_pressure": (250, 226),
    "woman_nozzle_position": (250, 226),
    "woman_water_pressure": (250, 226),
    "wide_wash_level": (250,),
    "brush_foam_level": (226,),
    "gesture": (226,),
    "night_light": (226,),
    "light_sensor": (250, 226),
    "auto_flush": (250, 226),
    "auto_cover": (250, 226),
    "smart_power": (250,),
    "foot_sensor": (250,),
    "auto_temp": (250,),
    "auto_small_flush": (250,),
    "close_cover_flush": (250,),
    "pre_wetting": (250,),
    "open_loop_bubble": (250,),
    "bubble": (250,),
    "auto_bubble": (250,),
    "atmosphere_light": (250,),
    # 除臭：只认 FA(250) 的 autoDeodorization（自动除臭设置），
    # 不再用 E9(233) 的 deodorizationSwitch（正在除臭状态）覆盖它，
    # 否则两帧语义不同、先后到达会互相覆盖导致开关抖动。
    "deodorization": (250,),
    "uv_disinfect": (250,),
    "filter_insufficient": (250,),
    "fault": (233,),
    "self_clean": (233,),
    "nozzle_clean": (233,),
    "replace_nozzle": (233,),
}


def _parse_fa(state: ToiletState, a: bytes) -> None:
    """解析 FA(250) 帧：主参数上报（dealWithFA）。"""
    b6 = a[6]
    state.water_temp = (b6 >> 4) & 0x07
    state.auto_cover = _bit(b6, 3)
    state.auto_flush = _bit(b6, 1)

    b7 = a[7]
    state.smart_power = _bit(b7, 7)
    state.hip_nozzle_position = (b7 >> 4) & 0x07
    state.seat_temp = b7 & 0x07

    b8 = a[8]
    state.light_sensor = _bit(b8, 7)
    state.hip_water_pressure = (b8 >> 4) & 0x07
    state.air_temp = b8 & 0x07

    b9 = a[9]
    state.woman_water_pressure = (b9 >> 4) & 0x0F
    state.woman_nozzle_position = b9 & 0x0F

    b10 = a[10]
    state.wind_speed = (b10 >> 4) & 0x07
    state.flushing_large = _bit(b10, 3)
    state.flushing_small = _bit(b10, 2)
    state.close_cover_flush = _bit(b10, 1)
    state.deodorization = _bit(b10, 0)

    b11 = a[11]
    state.uv_disinfect = _bit(b11, 5)
    state.atmosphere_light = _bit(b11, 4)
    state.auto_temp = _bit(b11, 3)

    b12 = a[12]
    state.auto_bubble = _bit(b12, 3)
    state.bubble = _bit(b12, 2)
    state.filter_insufficient = _bit(b12, 1)
    state.open_loop_bubble = _bit(b12, 4)
    state.pre_wetting = _bit(b12, 5)

    b13 = a[13]
    state.foot_sensor = _bit(b13, 5)
    state.auto_small_flush = _bit(b13, 4)
    state.wide_wash_level = b13 & 0x07


def _parse_e2(state: ToiletState, a: bytes) -> None:
    """解析 E2(226) 帧：参数上报（dealWithE2）。"""
    b6 = a[6]
    state.water_temp = (b6 >> 4) & 0x07
    state.auto_cover = _bit(b6, 3)
    state.auto_flush = _bit(b6, 1)
    state.gesture = _bit(b6, 2)
    state.night_light = _bit(b6, 0)

    b7 = a[7]
    state.hip_nozzle_position = (b7 >> 4) & 0x07
    state.seat_temp = b7 & 0x0F

    b8 = a[8]
    state.light_sensor = _bit(b8, 7)
    state.hip_water_pressure = (b8 >> 4) & 0x07
    state.air_temp = b8 & 0x07

    b9 = a[9]
    state.woman_water_pressure = (b9 >> 4) & 0x07
    state.woman_nozzle_position = b9 & 0x07
    if len(a) >= 13:
        state.brush_foam_level = a[10]


def _parse_ea(state: ToiletState, a: bytes) -> None:
    """解析 EA(234) 帧：盖板/座圈状态。"""
    b6 = a[6]
    state.ring_open = _bit(b6, 1)
    state.cover_open = _bit(b6, 3)
    state.cover_running = _bit(b6, 6)
    state.ring_running = _bit(b6, 5)


def _parse_e9(state: ToiletState, a: bytes) -> None:
    """解析 E9(233) 帧：工作状态/着座/故障（dealWithE9）。"""
    b6 = a[6]
    state.on_seat = _bit(b6, 7)
    # E9 byte[6] bit5 = deodorizationSwitch（当前正在除臭），
    # 语义与 FA 帧的 autoDeodorization（自动除臭设置）不同，
    # 不再写入 deodorization，避免与 FA 帧互相覆盖导致开关抖动。
    state.cover_open = _bit(b6, 3)

    # E9 byte[10].bit3 表示自动模式，bit5 表示助便洗；byte[9].bit7
    # 表示清洗移动，144 则是暖风移动。
    if len(a) >= 12:
        c = a[9]
        state.work_mode_known = True
        state.is_auto = len(a) >= 13 and _bit(a[10], 3)
        state.moving = c == 144 or (c not in (1, 2, 3, 131, 16) and _bit(c, 7))
        state.nozzle_clean = c == 3
        state.replace_nozzle = c == 131
        if c == 3:
            state.work_state = 1  # 喷嘴清洁
        elif c in (16, 144):
            state.work_state = 2  # 暖风
            state.work_mode = "dry"
        elif len(a) >= 13 and _bit(a[10], 5):
            state.work_state = 5  # 助便洗
            state.work_mode = "defecation_wash"
        elif _bit(c, 5):
            state.work_state = 3  # 臀洗
            state.work_mode = "auto_hip_wash" if state.is_auto else "hip_wash"
        elif _bit(c, 6):
            state.work_state = 4  # 妇洗
            state.work_mode = "auto_woman_wash" if state.is_auto else "woman_wash"
        else:
            state.work_mode = None
        # 其余（1/2 停止待机等）保持 0 = 待机

    # 自清洁开关（E9 e[11] bit0，帧足够长时才有）
    if len(a) >= 14:
        state.self_clean = _bit(a[11], 0)

    # 故障字节
    b7 = a[7]
    b8 = a[8]
    state.fault = bool((b7 & 0xFC) | b8)  # 排除着座/盖板位，只看故障位


# 至少要有解析所需的数据和末尾两个字节（校验、帧尾）。
_MIN_LENGTH = {0xFA: 16, 0xE2: 12, 0xEA: 9, 0xE9: 11}


def parse_frame(frame: bytes) -> ToiletState | None:
    """只接受马桶上报的完整帧，过滤查询回显、截断和校验失败的通知。"""
    if (
        len(frame) < 8
        or frame[:2] != b"\xf3\xf4"
        or frame[-1] != 0xFC
        or frame[3] != TOILET_ADDRESS
        or frame[2] != len(frame) - 4
        or frame[-2] != _checksum(frame)
    ):
        return None

    cmd = frame[5]
    if len(frame) < _MIN_LENGTH.get(cmd, 8):
        return None
    state = ToiletState(valid=True, frame_cmd=cmd)

    if cmd == 250:  # FA
        _parse_fa(state, frame)
    elif cmd == 226:  # E2
        _parse_e2(state, frame)
    elif cmd == 234:  # EA
        _parse_ea(state, frame)
    elif cmd == 233:  # E9
        _parse_e9(state, frame)
    elif cmd not in (0xEC, 0xC2, 0xE7):
        return None

    return state

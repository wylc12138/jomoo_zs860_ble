"""协调器：把实体操作翻译成 BLE 指令并刷新状态."""

from __future__ import annotations

import asyncio
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .client import JomooBleClient
from .const import (
    CONF_AIR_TEMP,
    CONF_AUTO_CONNECT,
    CONF_BRUSH_FOAM_LEVEL,
    CONF_CONN_MODE,
    CONF_DEFAULTS,
    CONF_IDLE_TIMEOUT,
    CONF_SCHEDULES,
    CONF_SEAT_TEMP,
    CONF_SWITCHES,
    CONF_WATER_TEMP,
    CONF_WIND_SPEED,
    CONN_MODE_ALWAYS,
    DEFAULT_IDLE_TIMEOUT,
    DOMAIN,
    LEVEL_KEEP,
    LOGGER,
    SWITCH_VALUE_OFF,
    SWITCH_VALUE_ON,
)
from .protocol import (
    AIR_TEMP_REVERSE,
    COMMANDS,
    FRAME_FIELDS,
    FUNC_MOVING_WASH,
    FUNC_PARA_SETTING,
    FUNC_STOP,
    FUNCTIONS,
    SEAT_TEMP_REVERSE,
    WASH_MODE_FUNCTIONS,
    WATER_TEMP_REVERSE,
    WIND_SPEED_REVERSE,
    ToiletState,
    build_brush_foam_setting,
)

# 这些开关与档位共用一个设置指令，恢复默认值时一起写入。
_PARAM_SWITCHES = {"auto_flush", "auto_cover", "night_light", "light_sensor"}
_SWITCH_FUNCTIONS = {"auto_temp": 2, "auto_deodorization": 18}
_SHORT_SWITCHES = {
    "auto_small_flush",
    "close_cover_flush",
    "foot",
    "atmosphere_light",
    "uv_disinfect",
    "pre_wetting",
    "auto_bubble",
}


# 参数档位/开关写入后，设备固件是异步应用的；立即回读会拿到旧值，
# 导致界面在约 2 秒后又回退成修改前的档位。给刷新加一个缓冲时间。
_SETTINGS_REFRESH_DELAY = 3.0
# 在收到“等于下发值”的设备回报前，最多保留乐观值这么久；超过后按真实上报显示，
# 避免设备始终不回报目标值时界面一直停留在乐观值。
_SETTINGS_CONFIRM_TIMEOUT = 10.0
# 参数写入后的延迟回读最多重试次数，配合 1.5s 间隔覆盖上面的确认超时窗口。
_SETTINGS_REFRESH_ATTEMPTS = 6


class JomooCoordinator(DataUpdateCoordinator[ToiletState]):
    """无轮询：按策略连接，接收通知并在连接后主动刷新状态."""

    def __init__(
        self, hass: HomeAssistant, client: JomooBleClient, entry: ConfigEntry
    ) -> None:
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}-{client.address}",
            update_interval=None,
        )
        self.client = client
        self.entry = entry
        # 乐观状态：下发成功但尚未收到上报时，临时用下发值显示，收到上报即被真实值覆盖
        self.optimistic: dict[str, Any] = {}
        # 参数写入后到设备真实回报之间，暂时忽略旧档位上报，避免界面约 2 秒后回退。
        # 值以“下发值”为准：只有设备回报相同值（确认生效）才结束乐观显示。
        self._pending_settings: dict[str, float] = {}
        self._pending_values: dict[str, Any] = {}
        self.brush_foam_level = int(entry.options.get(CONF_BRUSH_FOAM_LEVEL, 6))
        self._last_auto_wash_mode: str | None = None
        self.connected = False
        self._refresh_task: asyncio.Task | None = None
        self._refresh_requested: tuple[int, float] | None = None
        client.on_state = self._handle_state
        client.on_connectivity = self._handle_connectivity

    @callback
    def save_connection_options(self) -> None:
        """持久化页面上的连接配置，保留选项页中其他设置."""
        self.hass.config_entries.async_update_entry(
            self.entry,
            options={
                **self.entry.options,
                CONF_CONN_MODE: self.client.conn_mode,
                CONF_IDLE_TIMEOUT: self.client.idle_timeout,
                CONF_AUTO_CONNECT: self.client.auto_connect,
            },
        )

    @callback
    def apply_connection_options(self) -> None:
        """应用保存后的连接配置，无需重载或断开现有连接."""
        options = self.entry.options
        mode = options.get(CONF_CONN_MODE, CONN_MODE_ALWAYS)
        idle_timeout = options.get(CONF_IDLE_TIMEOUT, DEFAULT_IDLE_TIMEOUT)
        auto_connect = options.get(CONF_AUTO_CONNECT, True)
        schedules = options.get(CONF_SCHEDULES, "")
        if mode != self.client.conn_mode:
            self.client.set_mode(mode)
        if idle_timeout != self.client.idle_timeout:
            self.client.set_idle_timeout(idle_timeout)
        if auto_connect != self.client.auto_connect:
            self.client.set_auto_connect(auto_connect)
        if schedules != self.client.schedules:
            self.client.set_schedules(schedules)
        self.async_update_listeners()

    @property
    def active_work_mode(self) -> str | None:
        """当前清洗模式；优先采用刚下发但尚未回报的命令."""
        if "work_mode" in self.optimistic:
            return self.optimistic["work_mode"]
        state = self.data
        if state is None or not state.valid or not state.work_mode_known:
            return None
        return state.work_mode

    @property
    def wash_moving(self) -> bool | None:
        if "moving" in self.optimistic:
            return bool(self.optimistic["moving"])
        state = self.data
        if state is None or not state.valid or not state.work_mode_known:
            return None
        return state.moving

    @callback
    def _handle_connectivity(self, connected: bool) -> None:
        """连接状态变化时刷新实体（不改变马桶状态数据）."""
        self.connected = connected
        self.async_update_listeners()
        if not connected and self._refresh_task is not None:
            if self._refresh_task is not asyncio.current_task():
                self._refresh_task.cancel()
            self._refresh_task = None
            self._refresh_requested = None
        if connected:
            self._schedule_refresh(attempts=3)

    @callback
    def _schedule_refresh(self, attempts: int = 1, delay: float = 0.0) -> None:
        """合并排队的刷新请求，卸载时由配置条目取消。

        已有任务在跑时记住最新请求，任务结束后补跑，避免参数写入后的延迟刷新
        被连接时正在进行的刷新任务“吞掉”。
        """
        if self._refresh_task is not None and not self._refresh_task.done():
            previous = self._refresh_requested
            if previous is None:
                self._refresh_requested = (attempts, delay)
            else:
                # 合并时保留更大的重试次数和更长的缓冲，避免延迟刷新被更早的请求覆盖。
                self._refresh_requested = (
                    max(previous[0], attempts),
                    max(previous[1], delay),
                )
            return
        self._refresh_requested = None
        self._refresh_task = self.entry.async_create_background_task(
            self.hass,
            self._refresh_with_retry(attempts, delay),
            f"JOMOO refresh {self.client.address}",
            eager_start=False,
        )

    async def _refresh_with_retry(self, attempts: int = 3, delay: float = 0.0) -> None:
        """连接后带重试地拉状态，最多 attempts 次，每次间隔 1.5s.

        参数写入后的回读会持续到设备回报目标值（由 _handle_state 清空待确认项），
        而不是拿到第一帧旧状态就停止。
        """
        try:
            if delay > 0:
                await asyncio.sleep(delay)
            for i in range(attempts):
                if not self.client.connected:
                    return
                try:
                    state = await self.client.async_query_state()
                except HomeAssistantError as err:
                    LOGGER.debug("连接后查询状态失败: %s", err)
                    return
                if state is not None:
                    # 通知回调已经更新实体；若还有参数等待设备确认，则继续回读。
                    if not self._pending_settings:
                        return
                if i < attempts - 1:
                    await asyncio.sleep(1.5)
            LOGGER.debug("连接后 %d 次查询仍未拿到目标状态", attempts)
        finally:
            if self._refresh_task is asyncio.current_task():
                self._refresh_task = None
            if self._refresh_requested is not None:
                requested = self._refresh_requested
                self._refresh_requested = None
                self._schedule_refresh(*requested)

    async def async_shutdown(self) -> None:
        """卸载集成时停止状态刷新任务并断开 BLE."""
        task = self._refresh_task
        self._refresh_task = None
        self._refresh_requested = None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self.client.async_disconnect()
        await super().async_shutdown()

    @callback
    def _handle_state(self, state: ToiletState) -> None:
        """收到真实上报：仅清除该帧真实上报字段的乐观值，避免后到帧误清开关乐观值."""
        if state.frame_cmd == 233 and state.work_mode_known:
            if state.is_auto:
                if state.work_mode in ("auto_hip_wash", "auto_woman_wash"):
                    self._last_auto_wash_mode = state.work_mode
                elif state.work_mode in (None, "dry"):
                    # 自动模式进入暖风阶段时，E9 不再带臀洗/妇洗位；沿用上一阶段。
                    state.work_mode = self._last_auto_wash_mode
            else:
                self._last_auto_wash_mode = None
        cmd = state.frame_cmd
        now = self.hass.loop.time()
        # 确认超时后不再保留乐观值：之后到达的上报就是设备真实状态。
        for field in [
            field
            for field, deadline in self._pending_settings.items()
            if deadline <= now
        ]:
            self._pending_settings.pop(field, None)
            self._pending_values.pop(field, None)
        for field, frame_cmds in FRAME_FIELDS.items():
            if cmd not in frame_cmds or field not in self.optimistic:
                continue
            if field in self._pending_settings:
                # 设备异步生效前可能先回报旧档位；只有回报值等于下发值才确认生效，
                # 否则继续保留乐观值，避免界面在约 2 秒后又回退。
                expected = self._pending_values.get(field)
                incoming = getattr(state, field, None)
                if expected is None or incoming != expected:
                    continue
                # 即使已看到目标值，也至少等待异步生效窗口结束再放行；
                # 防止“新值帧”刚确认后，紧跟着的旧值帧又把合并状态覆盖回旧档位。
                confirm_after = (
                    self._pending_settings[field]
                    - _SETTINGS_CONFIRM_TIMEOUT
                    + _SETTINGS_REFRESH_DELAY
                )
                if now < confirm_after:
                    continue
                self._pending_settings.pop(field, None)
                self._pending_values.pop(field, None)
            self.optimistic.pop(field)
        self.async_set_updated_data(state)

    def _known(self, field: str, default: Any = None) -> Any:
        """只用于实体显示，不能作为参数回写。"""
        if field in self.optimistic:
            return self.optimistic[field]
        state = self.data
        if state is not None and state.valid and hasattr(state, field):
            val = getattr(state, field)
            if val is not None:
                return val
        return default

    @callback
    def _after_send(
        self,
        values: dict[str, Any],
        *,
        refresh_delay: float = 0.0,
        refresh_attempts: int = 1,
    ) -> None:
        """仅在写入成功后更新界面。"""
        if values:
            self.optimistic.update(values)
            if refresh_delay > 0:
                deadline = self.hass.loop.time() + _SETTINGS_CONFIRM_TIMEOUT
                self._pending_settings.update(
                    {field: deadline for field in values}
                )
                self._pending_values.update(values)
            self.async_update_listeners()
        self._schedule_refresh(delay=refresh_delay, attempts=refresh_attempts)

    async def async_send(
        self,
        command: str,
        optimistic_key: str | None = None,
        optimistic_value: Any = None,
    ) -> None:
        """所有携带档位的动作走相同的先读后写流程。"""
        if command in FUNCTIONS:
            await self.client.async_send_function(FUNCTIONS[command])
        else:
            await self.client.async_send(COMMANDS[command])
        self._after_send({optimistic_key: optimistic_value} if optimistic_key else {})

    async def _send_settings(self, changes: dict[str, int]) -> None:
        """仅覆盖本次操作指定的档位和开关。"""
        await self.client.async_send_function(FUNC_PARA_SETTING, **changes)
        self._after_send(
            changes,
            refresh_delay=_SETTINGS_REFRESH_DELAY,
            refresh_attempts=_SETTINGS_REFRESH_ATTEMPTS,
        )

    async def async_send_temperature(self, frame_field: str, level: int) -> None:
        await self._send_settings({frame_field: level})

    async def async_set_wash_mode(self, mode: str, enabled: bool) -> None:
        """启动指定清洗模式，关闭时只停止当前匹配的模式。"""
        if mode not in WASH_MODE_FUNCTIONS:
            return
        if enabled:
            function, woman_mode = WASH_MODE_FUNCTIONS[mode]
        elif self.active_work_mode == mode:
            function, woman_mode = FUNC_STOP, False
        else:
            return
        await self.client.async_send_function(function, woman_mode=woman_mode)
        self._after_send({"work_mode": mode if enabled else None, "moving": False})

    async def async_set_wash_moving(self, mode: str, enabled: bool) -> None:
        """在当前清洗/暖风模式间切换移动状态。"""
        if mode not in WASH_MODE_FUNCTIONS or self.active_work_mode != mode:
            return
        function, woman_mode = WASH_MODE_FUNCTIONS[mode]
        await self.client.async_send_function(
            FUNC_MOVING_WASH if enabled else function, woman_mode=woman_mode
        )
        self._after_send({"moving": enabled})

    async def async_set_brush_foam_level(self, level: int) -> None:
        """下发刷圈发泡档位，并保存最近选择以供 E2 回报前显示."""
        frame = build_brush_foam_setting(level)
        await self.client.async_send(frame)
        self.brush_foam_level = level
        self.optimistic["brush_foam_level"] = level
        self.hass.config_entries.async_update_entry(
            self.entry,
            options={**self.entry.options, CONF_BRUSH_FOAM_LEVEL: level},
        )
        self.async_update_listeners()

    async def async_send_para_switch(
        self, switch_field: str, value: bool, optimistic_key: str
    ) -> None:
        """四季温感和自动除臭有各自的动作码，其余为参数开关。"""
        if switch_field in _SWITCH_FUNCTIONS:
            await self.client.async_send_function(
                _SWITCH_FUNCTIONS[switch_field], toggle=(optimistic_key, value)
            )
            self._after_send({optimistic_key: value})
        elif switch_field in _PARAM_SWITCHES:
            await self._send_settings({switch_field: value})

    async def async_refresh_state(self) -> None:
        """每条有效通知都由 _handle_state 更新。"""
        await self.client.async_query_state()

    async def async_apply_defaults(self) -> None:
        """断电重启后手动恢复默认档位 + 开关：把“选项”页配置的默认值一次性下发.

        只下发用户配置过的项：
        - 档位：仅在配置为具体档位（非「不修改」）时下发
        - 开关：仅在配置为「开」或「关」时下发，「不修改」则跳过
        避免覆盖用户未配置的档位/开关。
        """
        saved = self.entry.options.get(CONF_DEFAULTS, {})

        # 档位文本 -> 数值；「不修改」/缺失 -> None（跳过该项）
        def _level(key: str, reverse: dict[str, int]) -> int | None:
            text = saved.get(key)
            if text is None or text == LEVEL_KEEP:
                return None
            return reverse.get(text)

        # 逐项解析：配置了具体档位的覆盖，未配置（「不修改」）的项稍后用真实状态补齐
        level_map = (
            (CONF_SEAT_TEMP, SEAT_TEMP_REVERSE, "seat_temp"),
            (CONF_WATER_TEMP, WATER_TEMP_REVERSE, "water_temp"),
            (CONF_AIR_TEMP, AIR_TEMP_REVERSE, "air_temp"),
            (CONF_WIND_SPEED, WIND_SPEED_REVERSE, "wind_speed"),
        )
        params: dict[str, int] = {}
        for conf_key, reverse, field in level_map:
            lv = _level(conf_key, reverse)
            if lv is not None:
                params[field] = lv

        switches = {
            key: value == SWITCH_VALUE_ON
            for key, value in self.entry.options.get(CONF_SWITCHES, {}).items()
            if value in (SWITCH_VALUE_ON, SWITCH_VALUE_OFF)
        }
        params.update({k: v for k, v in switches.items() if k in _PARAM_SWITCHES})
        if params:
            await self._send_settings(params)

        for key, value in switches.items():
            if key in _SWITCH_FUNCTIONS:
                attr = "deodorization" if key == "auto_deodorization" else key
                await self.async_send_para_switch(key, value, attr)
            elif key in _SHORT_SWITCHES:
                attr = "foot_sensor" if key == "foot" else key
                await self.async_send(f"{key}_{'on' if value else 'off'}", attr, value)

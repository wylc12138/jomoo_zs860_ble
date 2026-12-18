"""九牧马桶 BLE 连接管理（空闲超时 / 保持常连 / 定时连接 三选一）."""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable
from datetime import datetime, time as dtime, timedelta

from bleak import BleakClient
from bleak.exc import BleakError
from bleak_retry_connector import close_stale_connections_by_address

try:
    from bleak_retry_connector import wait_for_disconnect
except ImportError:  # pragma: no cover - 极老版本没有该函数时退化为纯 sleep
    wait_for_disconnect = None

from homeassistant.components.bluetooth import (
    async_ble_device_from_address,
    async_discovered_service_info,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later
import homeassistant.util.dt as dt_util

from .const import (
    CONF_AUTO_CONNECT,
    CONF_CONN_MODE,
    CONF_IDLE_TIMEOUT,
    CONF_SCHEDULES,
    CONN_MODE_ALWAYS,
    CONN_MODE_SCHEDULE,
    CONN_MODE_TIMEOUT,
    CONN_MODES,
    DEFAULT_IDLE_TIMEOUT,
    MAX_IDLE_TIMEOUT,
    MIN_IDLE_TIMEOUT,
    RECONNECT_DELAYS,
    LOGGER,
    STATE_TIMEOUT,
)
from .protocol import CHARACTERISTIC_UUID, COMMANDS, FRAME_FIELDS, ToiletState, parse_frame


# 连接阶段必须有明确上限，同时兼顾「秒连」与「失败快反馈」：
# - 单次建链最多 CONNECT_TIMEOUT 秒（短超时，快速反馈）
# - 失败后用 wait_for_disconnect 等设备/适配器释放，再抓最新广播重试
#   （与 bleak-retry-connector 的 establish_connection 同款机制，但单次超时可控）
# - 每个源最多 CONNECT_ATTEMPTS 次，覆盖设备间歇广播的可连接窗口
CONNECT_TIMEOUT = 6.0
CONNECT_ATTEMPTS = 2
CONNECT_RETRY_DELAY = 1.0
CONNECT_MAX_SOURCES = 2
START_NOTIFY_TIMEOUT = 3.0
STALE_CONNECTION_CLEANUP_TIMEOUT = 1.0
DISCONNECT_TIMEOUT = 5.0


def _parse_hhmm(text: str) -> int:
    """解析 "HH:MM" 为自午夜起的分钟数."""
    text = text.strip()
    if ":" not in text:
        raise ValueError(text)
    h_str, m_str = text.split(":", 1)
    h = int(h_str)
    m = int(m_str)
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError(text)
    return h * 60 + m


class JomooBleClient:
    """维护到马桶的 GATT 连接，缓存最近一次状态上报."""

    def __init__(
        self, hass: HomeAssistant, address: str, options: dict | None = None
    ) -> None:
        self.hass = hass
        self.address = address
        self.on_state: Callable[[ToiletState], None] | None = None
        self.on_connectivity: Callable[[bool], None] | None = None
        self._client: BleakClient | None = None
        self._lock = asyncio.Lock()
        self._state: ToiletState | None = None
        self._state_event = asyncio.Event()
        self._idle_unsub: Callable[[], None] | None = None
        self._schedule_unsub: Callable[[], None] | None = None
        self._reconnect_task: asyncio.Task | None = None
        self._manual_disconnect = False
        self._prev_fault: bool | None = None
        self._stable_fault = False

        opts = dict(options or {})
        self._conn_mode = opts.get(CONF_CONN_MODE, CONN_MODE_ALWAYS)
        if self._conn_mode not in CONN_MODES:
            self._conn_mode = CONN_MODE_ALWAYS
        self._idle_timeout = max(
            MIN_IDLE_TIMEOUT,
            min(MAX_IDLE_TIMEOUT, int(opts.get(CONF_IDLE_TIMEOUT, DEFAULT_IDLE_TIMEOUT))),
        )
        self._auto_connect = bool(opts.get(CONF_AUTO_CONNECT, True))
        self._schedules_raw = str(opts.get(CONF_SCHEDULES, "") or "")

    @property
    def state(self) -> ToiletState | None:
        return self._state

    @property
    def connected(self) -> bool:
        return self._client is not None and self._client.is_connected

    async def async_connect(self) -> None:
        """连接并订阅 FFE1 通知.

        逐源尝试，每个源最多重试 CONNECT_ATTEMPTS 次：单次建链超时很短（快速反馈），
        失败后等待设备/适配器释放，再抓最新广播重试，从而覆盖设备间歇广播的可连接
        窗口，在「秒连」与「失败快反馈」之间取得平衡。
        """
        if self.connected:
            return

        # 先有界清理残留半连接，避免上次被取消的建链卡在 BlueZ/代理端导致
        # "already in progress" 或建链超时。
        await self._cleanup_stale_connection()

        candidates = self._candidate_devices()
        if not candidates:
            raise HomeAssistantError(
                f"蓝牙范围内未找到 {self.address}，请确认 HA 蓝牙适配器或蓝牙代理可连接"
            )

        started = time.monotonic()
        last_err: Exception | None = None
        for device, source, rssi in candidates[:CONNECT_MAX_SOURCES]:
            for attempt in range(1, CONNECT_ATTEMPTS + 1):
                # 每次尝试前刷新设备，拿到最新广播，避免用过期的广播去连一个已休眠的设备
                target = self._freshest_device(source) or device
                client = BleakClient(
                    target, disconnected_callback=self._handle_disconnect
                )
                LOGGER.debug(
                    "开始连接 %s（source=%s, rssi=%s, 第 %d/%d 次）",
                    self.address,
                    source,
                    rssi,
                    attempt,
                    CONNECT_ATTEMPTS,
                )
                try:
                    async with asyncio.timeout(CONNECT_TIMEOUT + 1.0):
                        await client.connect(timeout=CONNECT_TIMEOUT)
                    await self._start_notify(client)
                except (BleakError, asyncio.TimeoutError) as err:
                    last_err = err
                    LOGGER.debug(
                        "连接 %s 失败（source=%s, 第 %d/%d 次）: %s",
                        self.address,
                        source,
                        attempt,
                        CONNECT_ATTEMPTS,
                        err,
                    )
                    await self._safe_disconnect(client)
                    # 等 BlueZ/代理真正释放该设备的连接，避免残留半连接让重试继续超时
                    if wait_for_disconnect is not None:
                        try:
                            async with asyncio.timeout(
                                STALE_CONNECTION_CLEANUP_TIMEOUT + CONNECT_RETRY_DELAY
                            ):
                                await wait_for_disconnect(target, CONNECT_RETRY_DELAY)
                        except Exception as wait_err:  # noqa: BLE001
                            LOGGER.debug("等待断开失败: %s", wait_err)
                            await asyncio.sleep(CONNECT_RETRY_DELAY)
                    else:
                        await asyncio.sleep(CONNECT_RETRY_DELAY)
                    continue

                # 连接成功
                self._client = client
                self._notify_connectivity(True)
                self._schedule_idle_disconnect()
                LOGGER.debug(
                    "%s 已连接，耗时 %.2fs（source=%s, 第 %d 次）",
                    self.address,
                    time.monotonic() - started,
                    source,
                    attempt,
                )
                # 与 sq9650 一致：连接后发一帧状态查询，验证链路可用并触发上报
                try:
                    async with asyncio.timeout(START_NOTIFY_TIMEOUT):
                        await client.write_gatt_char(
                            CHARACTERISTIC_UUID, COMMANDS["query_state"], response=False
                        )
                except (BleakError, asyncio.TimeoutError) as err:
                    LOGGER.debug("连接后查询状态失败: %s", err)
                return

            # 该源所有尝试都失败，换下一个源前清理残留
            await self._cleanup_stale_connection()

        await self._cleanup_stale_connection()
        infos = self._log_advertisement_sources()
        src_text = (
            "; ".join(
                f"{info.source} rssi={info.rssi} connectable={info.connectable}"
                for info in infos
            )
            or "无可用广播缓存"
        )
        err_name = type(last_err).__name__ if last_err is not None else "Unknown"
        if isinstance(last_err, asyncio.TimeoutError) and not str(last_err):
            detail = (
                f"连接超时（单次最多 {CONNECT_TIMEOUT:g} 秒，"
                f"每个源最多 {CONNECT_ATTEMPTS} 次）"
            )
        else:
            detail = str(last_err) or err_name
        LOGGER.info(
            "连接 %s 失败: %s（可预期，重连即可；详见 debug 日志）",
            self.address,
            err_name,
        )
        LOGGER.debug("连接 %s 失败详情: %r", self.address, last_err)
        raise HomeAssistantError(
            f"连接马桶失败（{err_name}: {detail}；广播 {src_text}）"
        ) from last_err

    @callback
    def _freshest_device(self, source: str | None = None):
        """返回最新广播对应的 BLEDevice：优先指定源，其次最新一条，最后官方 API 兜底."""
        infos = self._matching_infos()
        if source is not None:
            for info in infos:
                if str(getattr(info, "source", "") or "") == source:
                    return self._as_ble_device(info)
        if infos:
            newest = max(infos, key=lambda i: getattr(i, "time", 0.0))
            return self._as_ble_device(newest)
        fallback = async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        return self._as_ble_device(fallback) if fallback is not None else None

    async def _start_notify(self, client: BleakClient) -> None:
        """订阅通知；仅在首次订阅异常时做一次短重试."""
        try:
            async with asyncio.timeout(START_NOTIFY_TIMEOUT):
                await client.start_notify(CHARACTERISTIC_UUID, self._handle_notify)
        except (BleakError, asyncio.TimeoutError):
            # 部分代理在 GATT 服务刚可用时会短暂拒绝 CCCD 写入，200ms 后重试
            # 足够覆盖该窗口，同时避免所有正常连接都无条件等待。
            await asyncio.sleep(0.2)
            async with asyncio.timeout(START_NOTIFY_TIMEOUT):
                await client.start_notify(CHARACTERISTIC_UUID, self._handle_notify)

    async def _safe_disconnect(self, client: BleakClient) -> None:
        """有界断开一个尚未纳入管理的 client，失败忽略."""
        try:
            await asyncio.wait_for(client.disconnect(), timeout=DISCONNECT_TIMEOUT)
        except (BleakError, asyncio.TimeoutError):
            pass

    async def _cleanup_stale_connection(self) -> None:
        """有界清理 BlueZ/代理残留，避免清理本身拖慢连接操作."""
        try:
            async with asyncio.timeout(STALE_CONNECTION_CLEANUP_TIMEOUT):
                await close_stale_connections_by_address(self.address)
        except Exception as err:  # noqa: BLE001
            LOGGER.debug("清理残留连接失败: %s", err)

    @callback
    def _matching_infos(self) -> list:
        """该 MAC 近期（120s 内）的可连接广播缓存，过期的不参与连接.

        与 sq9650 原版一致用 120s：窗口过大会拿到过期广播，其连接参数已失效，
        导致建连后 Connection reset by peer。ZS860 间歇广播下 120s 足够命中。
        """
        now = time.monotonic()
        try:
            return [
                info
                for info in async_discovered_service_info(self.hass, connectable=True)
                if info.address.upper() == self.address.upper()
                and getattr(info, "time", now) >= now - 120
            ]
        except Exception as err:  # noqa: BLE001
            LOGGER.debug("读取广播缓存失败: %s", err)
            return []

    def _candidate_devices(self) -> list[tuple[object, str, int]]:
        """可尝试的连接源：本机 hci* 优先，其余按 RSSI 从强到弱，按 source 去重.

        与 sq9650 一致优先本机适配器，避免 HA 把「当前最优源」误判到远端代理，
        导致连接走错路径而超时。
        """
        local: list[tuple[object, str, int]] = []
        others: list[tuple[object, str, int]] = []
        seen: set[str] = set()
        for info in self._matching_infos():
            device = self._as_ble_device(info)
            if device is None:
                continue
            source = str(getattr(info, "source", "") or "")
            if not source or source in seen:
                continue
            seen.add(source)
            item = (device, source, int(getattr(info, "rssi", -127)))
            if source.lower().startswith("hci"):
                local.append(item)
            else:
                others.append(item)
        others.sort(key=lambda it: it[2], reverse=True)
        candidates = local + others

        # 官方 API 的 device 作为兜底（可能带更优的当前源）
        fallback = async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if fallback is not None:
            details = getattr(fallback, "details", None)
            src = str(getattr(details, "source", None) or "")
            if src and src not in seen:
                candidates.append(
                    (fallback, src, int(getattr(fallback, "rssi", -127)))
                )
        return candidates

    @staticmethod
    def _as_ble_device(info):
        """把蓝牙广播信息转成 bleak 需要的 BLEDevice（新版取其 .device）."""
        device = getattr(info, "device", None)
        return device if device is not None else info

    @callback
    def _log_advertisement_sources(self) -> list:
        """把 HA 缓存的广播来源/ RSSI 打到日志并返回，便于判断是代理还是本机适配器."""
        infos = self._matching_infos()
        if not infos:
            LOGGER.debug("%s 没有可连接的广播缓存（可能只被被动扫描器看到）", self.address)
        for info in infos:
            LOGGER.debug(
                "%s 广播来源=%s rssi=%s connectable=%s name=%s",
                self.address,
                info.source,
                info.rssi,
                info.connectable,
                info.name,
            )
        return infos

    async def async_send(self, frame: bytes) -> None:
        """下发一帧指令（写 FFE1，不需要响应）."""
        async with self._lock:
            if not self.connected:
                await self.async_connect()
            assert self._client is not None
            try:
                await self._client.write_gatt_char(
                    CHARACTERISTIC_UUID, frame, response=False
                )
            except BleakError as err:
                await self._drop_connection()
                raise HomeAssistantError(f"指令下发失败: {err}") from err
            self._schedule_idle_disconnect()

    async def async_query_state(self, timeout: float = STATE_TIMEOUT) -> ToiletState | None:
        """查询状态并等待上报；超时返回 None.

        先发 E2 查询（quaryDeviceState），若短时间内没等到，再补发一次，
        模拟小程序 onDeviceReady 的二次查询，提高拿到状态的命中率。
        """
        async with self._lock:
            if not self.connected:
                await self.async_connect()
            assert self._client is not None

            self._state_event.clear()
            try:
                await self._client.write_gatt_char(
                    CHARACTERISTIC_UUID, COMMANDS["query_state"], response=False
                )
            except BleakError as err:
                await self._drop_connection()
                raise HomeAssistantError(f"状态查询失败: {err}") from err
            self._schedule_idle_disconnect()

            try:
                await asyncio.wait_for(self._state_event.wait(), timeout)
            except asyncio.TimeoutError:
                # 第一帧没等到，补发一次（模拟小程序 onDeviceReady 的二次查询），
                # 但不再额外 sleep，避免弱信号下每次查询都多拖 1 秒。
                self._state_event.clear()
                try:
                    await self._client.write_gatt_char(
                        CHARACTERISTIC_UUID, COMMANDS["query_state"], response=False
                    )
                except BleakError as err:
                    await self._drop_connection()
                    raise HomeAssistantError(f"状态查询失败: {err}") from err
                try:
                    await asyncio.wait_for(self._state_event.wait(), timeout)
                except asyncio.TimeoutError:
                    LOGGER.debug("等待 %s 状态上报超时", self.address)
                    return None
            return self._state

    async def async_connect_now(self) -> None:
        """手动连接（“连接”按钮）：成功后按当前模式决定后续行为."""
        self._manual_disconnect = False
        async with self._lock:
            await self.async_connect()

    async def async_disconnect(self) -> None:
        """手动断开（“断开”按钮/卸载集成时调用）：停止自动重连直到下次手动连接或切换模式."""
        self._manual_disconnect = True
        self._cancel_timers()
        await self._drop_connection()

    async def _internal_disconnect(self) -> None:
        """内部断开（空闲超时/定时窗口结束），不改变「手动断开」语义."""
        await self._drop_connection()

    async def _drop_connection(self) -> None:
        client, self._client = self._client, None
        if client is None:
            return
        try:
            # 断开加超时保护：ESPHome 代理下 disconnect 可能卡住，
            # 卡太久会残留半连接，导致下次重连 20s×3 全超时。
            await asyncio.wait_for(client.disconnect(), timeout=DISCONNECT_TIMEOUT)
        except (BleakError, asyncio.TimeoutError):
            pass
        # 有界清理 BlueZ/代理端残留，避免下次重连撞上残留。
        await self._cleanup_stale_connection()
        self._notify_connectivity(False)
        LOGGER.debug("%s 已断开", self.address)

    def _schedule_idle_disconnect(self) -> None:
        """重置空闲计时（仅「空闲自动断开」模式），超时后自动断开."""
        if self._conn_mode != CONN_MODE_TIMEOUT:
            return
        if self._idle_unsub is not None:
            self._idle_unsub()
        self._idle_unsub = async_call_later(
            self.hass, self._idle_timeout, self._idle_disconnect
        )

    @callback
    def _idle_disconnect(self, _now=None) -> None:
        self._idle_unsub = None
        self.hass.async_create_task(self._internal_disconnect())

    @callback
    def _handle_disconnect(self, client: BleakClient) -> None:
        """链路被对端/代理断开时清掉引用；常连/定时模式下自动重连."""
        if client is self._client:
            self._client = None
            self._notify_connectivity(False)
        LOGGER.debug("%s 链路已断开", self.address)
        if self._keep_alive() and not self._manual_disconnect:
            self._schedule_reconnect()

    # ---- 连接策略配置 ----
    @property
    def conn_mode(self) -> str:
        return self._conn_mode

    @property
    def idle_timeout(self) -> int:
        return self._idle_timeout

    @property
    def auto_connect(self) -> bool:
        return self._auto_connect

    @property
    def schedules(self) -> str:
        return self._schedules_raw

    def set_mode(self, mode: str) -> None:
        """切换连接模式（下拉选择），立即生效并重建定时器."""
        if mode not in CONN_MODES:
            return
        self._conn_mode = mode
        self._manual_disconnect = False
        self._apply_connection_config()
        # 切到定时模式且当前不在窗口内时，立即断开，避免残留常连
        if (
            self._conn_mode == CONN_MODE_SCHEDULE
            and self.connected
            and not self._in_any_window()
        ):
            self.hass.async_create_task(self._internal_disconnect())
        self._maybe_keepalive()

    def set_idle_timeout(self, seconds: int) -> None:
        """调整空闲断开秒数（仅「空闲自动断开」模式生效）."""
        self._idle_timeout = max(MIN_IDLE_TIMEOUT, min(MAX_IDLE_TIMEOUT, int(seconds)))
        if self._conn_mode == CONN_MODE_TIMEOUT and self.connected:
            self._schedule_idle_disconnect()

    def set_auto_connect(self, enabled: bool) -> None:
        """设置是否在集成启动时自动连接."""
        self._auto_connect = bool(enabled)
        if self._auto_connect:
            self._manual_disconnect = False
            self._maybe_keepalive()

    def set_schedules(self, raw: str) -> None:
        """设置定时连接时间段（逗号/分号/换行分隔，如 08:00-09:00,21:30-23:00）."""
        self._schedules_raw = raw or ""
        if self._conn_mode == CONN_MODE_SCHEDULE:
            self._apply_connection_config()
            self._maybe_keepalive()

    def start(self) -> None:
        """集成启动时调用：建立定时任务，并按配置决定是否自动连接."""
        self._apply_connection_config()
        if self._auto_connect:
            self._maybe_keepalive()

    # ---- 策略内部实现 ----
    def _keep_alive(self) -> bool:
        """当前是否应主动保持连接（常连 / 定时窗口内）."""
        if self._conn_mode == CONN_MODE_ALWAYS:
            return True
        if self._conn_mode == CONN_MODE_SCHEDULE:
            return self._in_any_window()
        return False

    def _maybe_keepalive(self) -> None:
        if self._keep_alive() and not self._manual_disconnect and not self.connected:
            # 启动、重载或手动切换到常连/有效定时窗口时立即发起首轮连接；
            # 只有失败后的后续尝试才使用退避间隔。
            self._schedule_reconnect(immediate=True)

    def _apply_connection_config(self) -> None:
        """按当前模式重建定时器/重连任务."""
        self._cancel_timers()
        if self._conn_mode == CONN_MODE_SCHEDULE:
            self._apply_schedule()
        elif self._conn_mode == CONN_MODE_TIMEOUT and self.connected:
            self._schedule_idle_disconnect()

    def _cancel_timers(self) -> None:
        if self._idle_unsub is not None:
            self._idle_unsub()
            self._idle_unsub = None
        if self._schedule_unsub is not None:
            self._schedule_unsub()
            self._schedule_unsub = None
        if self._reconnect_task is not None:
            self._reconnect_task.cancel()
            self._reconnect_task = None

    def _schedule_reconnect(self, immediate: bool = False) -> None:
        """启动自动重连循环（若尚未在跑）."""
        if self._reconnect_task is not None:
            return
        self._reconnect_task = self.hass.async_create_task(
            self._reconnect_loop(immediate=immediate)
        )

    async def _reconnect_loop(self, immediate: bool = False) -> None:
        """带退避地持续重连，直到连上或不再需要保持连接."""
        attempt = 0
        first_attempt = True
        task = asyncio.current_task()
        try:
            while not self.connected:
                if not self._keep_alive() or self._manual_disconnect:
                    break
                if immediate and first_attempt:
                    delay = 0
                else:
                    # 立即首连失败后，下一次仍从 5 秒开始退避；
                    # 非立即重连沿用 5 / 10 / 30 / 60 秒顺序。
                    delay_index = max(attempt - 1, 0) if immediate else attempt
                    delay = RECONNECT_DELAYS[
                        min(delay_index, len(RECONNECT_DELAYS) - 1)
                    ]
                first_attempt = False
                if delay:
                    await asyncio.sleep(delay)
                if not self._keep_alive() or self._manual_disconnect or self.connected:
                    break
                try:
                    await self.async_connect()
                    attempt = 0
                except HomeAssistantError:
                    attempt += 1
        finally:
            # 仅当仍是当前任务时才清引用，避免切换模式取消旧任务后，
            # 旧任务 finally 把新任务引用误清导致重复重连循环。
            if self._reconnect_task is task:
                self._reconnect_task = None

    # ---- 定时连接 ----
    def _parse_schedules(self) -> list[tuple[int, int]]:
        """把时间段字符串解析成 [(start_min, end_min), ...]."""
        windows: list[tuple[int, int]] = []
        for raw in re.split(r"[,;\n]+", self._schedules_raw):
            raw = raw.strip()
            if not raw or "-" not in raw:
                continue
            start_str, end_str = raw.split("-", 1)
            try:
                start = _parse_hhmm(start_str)
                end = _parse_hhmm(end_str)
            except ValueError:
                continue
            if start == end:
                continue
            windows.append((start, end))
        return windows

    def _in_any_window(self) -> bool:
        now = dt_util.now()
        m = now.hour * 60 + now.minute + now.second / 60.0
        for start, end in self._parse_schedules():
            if start < end:
                if start <= m < end:
                    return True
            elif m >= start or m < end:  # 跨天窗口，如 23:00-01:00
                return True
        return False

    def _next_event(self) -> tuple[datetime, str] | None:
        """返回下一个时间边界 (时刻, "connect"|"disconnect")，无则 None."""
        windows = self._parse_schedules()
        if not windows:
            return None
        now = dt_util.now()
        tz = now.tzinfo
        today = now.date()
        best: tuple[datetime, str] | None = None
        for day_offset in (0, 1):
            day = today + timedelta(days=day_offset)
            for start, end in windows:
                for kind, minutes in (("connect", start), ("disconnect", end)):
                    dt = datetime.combine(
                        day, dtime(minutes // 60, minutes % 60), tzinfo=tz
                    )
                    if dt > now and (best is None or dt < best[0]):
                        best = (dt, kind)
        return best

    def _apply_schedule(self) -> None:
        """安排下一个时间边界的定时器."""
        if self._schedule_unsub is not None:
            self._schedule_unsub()
            self._schedule_unsub = None
        event = self._next_event()
        if event is None:
            return
        dt, _kind = event
        delay = (dt - dt_util.now()).total_seconds()
        if delay < 0:
            delay = 0
        self._schedule_unsub = async_call_later(
            self.hass, delay, self._on_schedule_boundary
        )

    @callback
    def _on_schedule_boundary(self, _now=None) -> None:
        self._schedule_unsub = None
        self.hass.async_create_task(self._schedule_tick())

    async def _schedule_tick(self) -> None:
        """时间边界到达：进入窗口则连接，离开窗口则断开，再安排下一个边界."""
        if self._in_any_window():
            if not self.connected:
                self._manual_disconnect = False
                try:
                    await self.async_connect()
                except HomeAssistantError:
                    LOGGER.debug("%s 定时连接失败", self.address)
        elif self.connected:
            await self._internal_disconnect()
        self._apply_schedule()

    def _notify_connectivity(self, connected: bool) -> None:
        if self.on_connectivity is not None:
            self.on_connectivity(connected)

    def _handle_notify(self, _char, data: bytearray) -> None:
        raw = bytes(data)
        LOGGER.debug("%s 收到上报 %s", self.address, raw.hex())
        state = parse_frame(raw)
        if state is None:
            return
        LOGGER.debug(
            "%s 解析: work=%s fault=%02X %02X %02X",
            self.address,
            state.work_state,
            raw[8] if len(raw) > 8 else 0,
            raw[9] if len(raw) > 9 else 0,
            raw[10] if len(raw) > 10 else 0,
        )
        # 故障位需连续两帧一致才对外公布，过滤设备逐帧抖动的单个状态位
        if state.fault == self._prev_fault:
            self._stable_fault = state.fault
        self._prev_fault = state.fault
        state.fault = self._stable_fault

        # 状态合并：E2(档位) 与 FA(开关) 互补，合并到同一份状态，
        # 避免后到的帧覆盖掉先到帧里已有的字段。
        self._state = self._merge_state(self._state, state)
        self._state_event.set()
        if self.on_state is not None:
            self.on_state(self._state)

    @staticmethod
    def _merge_state(old: ToiletState | None, new: ToiletState) -> ToiletState:
        """合并两帧状态：仅用新帧“真正上报”的字段覆盖旧值，其余保留.

        E2(226) 上报档位/部分开关，FA(250) 上报完整开关，E9(233) 上报工作状态，
        它们互补。按 FRAME_FIELDS 判断新帧覆盖哪些字段，避免后到的 E2 帧
        把 FA 帧已读到的开关覆盖成 False。
        """
        if old is None or not old.valid:
            return new
        import dataclasses
        merged = dataclasses.replace(old)
        cmd = new.frame_cmd
        for field_name, frame_cmds in FRAME_FIELDS.items():
            if cmd in frame_cmds:
                setattr(merged, field_name, getattr(new, field_name))
        merged.valid = True
        merged.frame_cmd = cmd
        return merged

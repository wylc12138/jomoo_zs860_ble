"""Exercise real HA task tracking and BLE control with a simulated GATT peer."""

import asyncio
from tempfile import TemporaryDirectory
from types import MappingProxyType, SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.jomoo_zs860_ble import DOMAIN, JomooBleClient, JomooCoordinator
from custom_components.jomoo_zs860_ble import client as ble
from custom_components.jomoo_zs860_ble.climate import CLIMATES, JomooClimate
from custom_components.jomoo_zs860_ble.coordinator import (
    _SETTINGS_CONFIRM_TIMEOUT,
    _SETTINGS_REFRESH_ATTEMPTS,
    _SETTINGS_REFRESH_DELAY,
)
from custom_components.jomoo_zs860_ble.protocol import (
    COMMANDS,
    ToiletState,
    build_toilet_function,
    parse_frame,
)


def report(cmd: int, *data: int) -> bytes:
    """Build a notification independently of the production encoder."""
    body = bytes((len(data) + 4, 0x21, 0x92, cmd, *data))
    return b"\xf3\xf4" + body + bytes((sum(body) % 256, 0xFC))


# Night light and gesture only in E2. Power save, speed and width only in FA.
E2 = report(0xE2, 0x4F, 0x32, 0xD3, 0x24, 9)
FA = report(0xFA, 0x4A, 0xB2, 0xD3, 0x24, 0x40, 0, 0, 0x35)
E9 = report(0xE9, 0x80, 0, 0, 1, 0, 0)
EA = report(0xEA, 0x0A)
PARAMS = bytes.fromhex("4f b2 d3 50 00 40")
QUERY = COMMANDS["query_state"]


class ControlTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.hass = HomeAssistant(self.enterContext(TemporaryDirectory()))
        self.options = {"defaults": {}, "switches": {}}
        self.entry = ConfigEntry(
            domain=DOMAIN,
            version=1,
            minor_version=1,
            source="user",
            title="Test",
            unique_id="Test",
            discovery_keys=MappingProxyType({}),
            subentries_data=(),
            data={"address": "00:11:22:33:44:55"},
            options=self.options,
        )
        self.client = JomooBleClient(self.hass, self.entry)
        self.coordinator = JomooCoordinator(self.hass, self.client, self.entry)
        self.writes = []
        self.responses = [(E2, FA)]
        self.peer = SimpleNamespace(is_connected=True, write_gatt_char=self.write)
        self.client._client = self.peer
        self.enterContext(patch.object(ble, "STATE_TIMEOUT", 0.01))
        # Isolate each command from its subsequent UI refresh.
        self.enterContext(patch.object(self.coordinator, "_schedule_refresh"))

    async def asyncTearDown(self):
        self.client._client = None
        await self.coordinator.async_shutdown()

    async def write(self, _uuid, frame, *, response):
        self.assertFalse(response)
        self.writes.append(frame)
        if frame == QUERY:
            for raw in self.responses.pop(0):
                asyncio.get_running_loop().call_soon(self.notify, raw)

    def notify(self, raw):
        self.client._handle_notify(None, bytearray(raw))

    def assert_control(self, cmd, params=PARAMS):
        query, frame = self.writes[-2:]
        self.assertEqual(query, QUERY)
        self.assertEqual(len(frame), 19)
        self.assertEqual(frame[5], cmd)
        self.assertEqual(frame[6:12], params)
        self.assertEqual(frame[-2], sum(frame[2:-2]) % 256)

    async def test_level_preserves_flags_and_unrelated_levels(self):
        self.coordinator.optimistic.update(wind_speed=1, auto_cover=False)
        self.responses = [(EA, FA, E9, E2)]
        await self.coordinator.async_send_temperature("seat_temp", 5)
        self.assert_control(25, bytes.fromhex("4f b5 d3 50 00 40"))

    async def test_defaults_only_override_explicit_fields(self):
        self.options.update(
            defaults={"water_temp": "常温", "seat_temp": "不修改"},
            switches={"auto_flush": "off", "auto_cover": "keep"},
        )
        await self.coordinator.async_apply_defaults()
        self.assertEqual(len(self.writes), 2)
        self.assert_control(25, bytes.fromhex("0d b2 d3 50 00 40"))

    async def test_all_level_defaults_still_need_device_flags(self):
        self.options["defaults"] = {
            "water_temp": "标准",
            "seat_temp": "标准",
            "air_temp": "标准",
            "wind_speed": "3档",
        }
        await self.coordinator.async_apply_defaults()
        self.assert_control(25, bytes.fromhex("3f b3 d2 50 00 30"))

    async def test_buttons_and_cleaning_actions(self):
        for name, code in (
            ("flush_large", 14),
            ("flush_small", 15),
            ("stop", 0),
            ("cover_open", 17),
            ("cover_close", 16),
            ("ring_open", 19),
            ("ring_close", 17),
            ("deodorization", 18),
            ("nozzle_clean_on", 9),
            ("replace_nozzle_on", 22),
        ):
            with self.subTest(name=name):
                self.responses = [(E2, E9, FA)]
                await self.coordinator.async_send(name)
                self.assert_control(code)

    async def test_wash_modes_use_their_own_nozzle_and_pressure(self):
        for mode, code in (
            ("hip_wash", 8),
            ("woman_wash", 11),
            ("defecation_wash", 10),
            ("auto_hip_wash", 12),
            ("auto_woman_wash", 7),
            ("dry", 4),
        ):
            with self.subTest(mode=mode):
                self.responses = [(FA, E2), (E2, FA), (E2, FA)]
                params = (
                    bytes.fromhex("4f c2 a3 50 00 40") if "woman" in mode else PARAMS
                )
                await self.coordinator.async_set_wash_mode(mode, True)
                self.assert_control(code, params)
                await self.coordinator.async_set_wash_moving(mode, True)
                self.assert_control(5, params)
                await self.coordinator.async_set_wash_mode(mode, False)
                self.assert_control(0)

    async def test_switch_preserves_other_bits(self):
        await self.coordinator.async_send_para_switch(
            "light_sensor", False, "light_sensor"
        )
        self.assert_control(25, bytes.fromhex("4f b2 53 50 00 40"))

    async def test_toggle_does_not_invert_an_already_correct_setting(self):
        self.responses = [(E2, FA), (E2, FA)]
        await self.coordinator.async_send_para_switch("auto_temp", False, "auto_temp")
        self.assertEqual(self.writes, [QUERY])
        await self.coordinator.async_send_para_switch(
            "auto_deodorization", True, "deodorization"
        )
        self.assert_control(18)

    async def test_climate_level_after_retry(self):
        self.responses = [(E9,), (FA, E2)]
        climate = JomooClimate(self.coordinator, CLIMATES[0])
        self.assertIsNone(climate.native_current_temperature)
        # 37 度映射到座温 4 档（偏高），而不是把摄氏度值直接当档位。
        await climate.async_set_temperature(temperature=37.0)
        self.assertEqual(len(self.writes), 3)
        self.assert_control(25, bytes.fromhex("4f b4 d3 50 00 40"))
        self.assertEqual(climate.native_target_temperature, 37.0)

    async def test_climate_temperature_zero_turns_off(self):
        self.responses = [(E2, FA)]
        climate = JomooClimate(self.coordinator, CLIMATES[0])
        await climate.async_set_temperature(temperature=0)
        self.assert_control(25, bytes.fromhex("4f b0 d3 50 00 40"))
        self.assertEqual(climate.native_target_temperature, 0.0)
        self.assertEqual(climate.hvac_mode, climate.hvac_modes[0])

    async def test_climate_discrete_temperature_range(self):
        # 0 档不再作为可选温度，最低可选温度为最低加热档；
        # 步长与档位温差一致，前端 +/- 只能落在预设档位上。
        seat, water, air = CLIMATES
        self.assertEqual((seat.min_temp, seat.max_temp, seat.step), (31.0, 39.0, 2.0))
        self.assertEqual((water.min_temp, water.max_temp, water.step), (32.0, 38.0, 1.5))
        self.assertEqual((air.min_temp, air.max_temp, air.step), (35.0, 50.0, 5.0))

    async def test_climate_temperature_snaps_to_nearest_preset(self):
        self.responses = [(E2, FA)]
        climate = JomooClimate(self.coordinator, CLIMATES[0])
        # 32 不是预设档位，应吸附到最近的 31（档位 1），而不是写入任意值。
        await climate.async_set_temperature(temperature=32.0)
        self.assert_control(25, bytes.fromhex("4f b1 d3 50 00 40"))
        self.assertEqual(climate.native_target_temperature, 31.0)

    async def test_climate_off_then_heat_resumes_lowest_preset(self):
        self.responses = [(E2, FA)]
        climate = JomooClimate(self.coordinator, CLIMATES[0])
        await climate.async_set_hvac_mode(climate.hvac_modes[1])  # HEAT
        self.assert_control(25, bytes.fromhex("4f b1 d3 50 00 40"))
        self.assertEqual(climate.native_target_temperature, 31.0)
        self.assertEqual(climate.hvac_mode, climate.hvac_modes[1])

    async def test_temperature_setting_defers_refresh(self):
        self.responses = [(E2, FA)]
        self.coordinator._schedule_refresh.reset_mock()
        await self.coordinator.async_send_temperature("seat_temp", 0)
        self.coordinator._schedule_refresh.assert_called_once_with(
            delay=_SETTINGS_REFRESH_DELAY, attempts=_SETTINGS_REFRESH_ATTEMPTS
        )

    async def test_seat_temp_off_ignores_stale_reports_within_settle_window(self):
        self.responses = [(E2, FA)]
        await self.coordinator.async_send_temperature("seat_temp", 0)
        self.assert_control(25, bytes.fromhex("4f b0 d3 50 00 40"))
        self.assertEqual(self.coordinator.optimistic["seat_temp"], 0)
        self.assertIn("seat_temp", self.coordinator._pending_settings)

        # 设备异步生效前可能先回报旧档位（seat_temp=2），缓冲期内不得回退乐观值。
        stale_e2 = report(0xE2, 0x4F, 0x32, 0xD3, 0x24, 9)
        stale_fa = report(0xFA, 0x4A, 0xB2, 0xD3, 0x24, 0x40, 0, 0, 0x35)
        self.notify(stale_e2)
        self.assertEqual(self.coordinator.optimistic["seat_temp"], 0)
        self.notify(stale_fa)
        self.assertEqual(self.coordinator.optimistic["seat_temp"], 0)

        # 缓冲期结束后的上报才是设备真实状态，应覆盖乐观值。
        self.coordinator._pending_settings["seat_temp"] = self.hass.loop.time() - 0.01
        self.notify(stale_fa)
        self.assertNotIn("seat_temp", self.coordinator.optimistic)

    async def test_setting_confirmation_waits_for_settle_window(self):
        self.responses = [(E2, FA)]
        await self.coordinator.async_send_temperature("seat_temp", 0)
        self.assertIn("seat_temp", self.coordinator.optimistic)

        # 设备提前回报了目标值 0，但异步生效窗口尚未结束，仍继续保留乐观值，
        # 防止随后到达的旧值帧把合并状态覆盖回旧档位。
        matching_e2 = report(0xE2, 0x4F, 0x30, 0xD3, 0x24, 9)
        self.notify(matching_e2)
        self.assertEqual(self.coordinator.optimistic["seat_temp"], 0)

        # 生效窗口结束后，相同回报才真正确认写入结果。
        now = self.hass.loop.time()
        self.coordinator._pending_settings["seat_temp"] = (
            now + _SETTINGS_CONFIRM_TIMEOUT - _SETTINGS_REFRESH_DELAY - 0.01
        )
        self.notify(matching_e2)
        self.assertNotIn("seat_temp", self.coordinator.optimistic)

    async def test_out_of_range_nozzle_cannot_toggle_power_save(self):
        self.responses = [(E2, report(0xFA, 0x4A, 0x32, 0xD3, 0x2C, 0x40, 0, 0, 5))]
        with self.assertRaises(HomeAssistantError):
            await self.coordinator.async_set_wash_mode("woman_wash", True)
        self.assertEqual(self.writes, [QUERY])

    async def test_actual_zero_levels_are_not_replaced(self):
        self.responses = [(report(0xE2, *bytes(4)), report(0xFA, *bytes(8)))]
        await self.coordinator.async_send("stop")
        self.assert_control(0, bytes(6))

    async def test_incomplete_queries_never_write_even_with_cached_state(self):
        self.notify(E2)
        self.notify(FA)
        self.coordinator.optimistic["seat_temp"] = 3
        for frames in ((), (E9, EA), (E2,), (FA,), (QUERY, FA), (FA[:-1], E2)):
            with self.subTest(frames=frames):
                self.writes.clear()
                self.responses = [frames, frames]
                with self.assertRaises(HomeAssistantError):
                    await self.coordinator.async_send_temperature("seat_temp", 4)
                self.assertEqual(self.writes, [QUERY, QUERY])
                self.assertNotEqual(self.coordinator.optimistic.get("seat_temp"), 4)

    async def test_partial_retries_cannot_be_combined(self):
        self.responses = [(E2,), (FA,)]
        with self.assertRaises(HomeAssistantError):
            await self.coordinator.async_send("stop", "nozzle_clean", False)
        self.assertEqual(self.writes, [QUERY, QUERY])
        self.assertNotIn("nozzle_clean", self.coordinator.optimistic)

    async def test_timeout_blocks_defaults_switches_and_wash(self):
        self.options["defaults"] = {"air_temp": "最高"}
        for operation in (
            self.coordinator.async_apply_defaults,
            lambda: self.coordinator.async_send_para_switch(
                "auto_cover", True, "auto_cover"
            ),
            lambda: self.coordinator.async_set_wash_mode("hip_wash", True),
        ):
            self.responses = [(EA,), (E9,)]
            with self.assertRaises(HomeAssistantError):
                await operation()
        self.assertEqual(self.writes, [QUERY] * 6)
        self.assertFalse(self.coordinator.optimistic)

    async def test_disconnect_before_write_aborts(self):
        self.client._manual_disconnect = True
        self.responses = [()]
        task = asyncio.create_task(self.coordinator.async_send("flush_large"))
        await asyncio.sleep(0)
        self.notify(E2)
        self.notify(FA)
        self.client._handle_disconnect(self.peer)
        with self.assertRaises(HomeAssistantError):
            await task
        self.assertEqual(self.writes, [QUERY])

    async def test_concurrent_actions_read_separately(self):
        updated_e2 = report(0xE2, 0x4F, 0x35, 0xD3, 0x24)
        self.responses = [(E2, FA), (FA, updated_e2)]
        await asyncio.gather(
            self.coordinator.async_send_temperature("seat_temp", 5),
            self.coordinator.async_send("ring_open"),
        )
        self.assertEqual([f[5] for f in self.writes], [0xE2, 25, 0xE2, 19])
        self.assert_control(19, bytes.fromhex("4f b5 d3 50 00 40"))

    async def test_malformed_frames_and_missing_fields(self):
        corrupt = bytearray(E2)
        corrupt[6] ^= 1
        invalid_length = bytearray(FA)
        invalid_length[2] -= 1
        invalid_length[-2] = sum(invalid_length[2:-2]) % 256
        for raw in (
            corrupt,
            invalid_length,
            report(0xFA, *bytes(7)),
            report(0xE2, *bytes(3)),
            QUERY,
            E9[:8],
            b"",
        ):
            self.assertIsNone(parse_frame(raw))
        for state in (ToiletState(), parse_frame(E2), parse_frame(FA), parse_frame(EA)):
            with self.assertRaises(ValueError):
                build_toilet_function(25, state)

    async def test_short_switch_does_not_write_any_levels(self):
        await self.coordinator.async_send("foot_on")
        self.assertEqual(self.writes, [COMMANDS["foot_on"]])

    async def test_out_of_range_reconnect_does_not_block_ha_startup(self):
        self.client._client = None
        self.client.async_connect = AsyncMock(side_effect=HomeAssistantError("offline"))
        self.client.start()
        task = self.client._reconnect_task
        async with asyncio.timeout(1):
            await self.hass.async_block_till_done()
        self.client.async_connect.assert_awaited_once()
        self.assertIn(task, self.entry._background_tasks)
        self.assertFalse(task.done())
        await self.client.async_disconnect()
        await asyncio.gather(task, return_exceptions=True)
        self.assertTrue(task.cancelled())

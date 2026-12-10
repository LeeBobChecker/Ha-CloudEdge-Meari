"""Offline regressions for the Camera on/off switch and PetTec entity defaults."""

from __future__ import annotations

import importlib
import sys
import unittest
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

from debug_tools.bootstrap import _bootstrap_integration_modules

MODULES = _bootstrap_integration_modules()
COORDINATOR = MODULES["coordinator"].CloudEdgeMeariCoordinator
CAMERA = MODULES["camera"].CloudEdgeMeariCamera


def load_switch() -> ModuleType:
    """Import the switch platform with the one HA stub it needs beyond the bootstrap."""
    switch_stub = ModuleType("homeassistant.components.switch")
    switch_stub.SwitchEntity = type("SwitchEntity", (), {})
    with patch.dict(sys.modules, {"homeassistant.components.switch": switch_stub}):
        return importlib.import_module("custom_components.cloudplus.switch")


SWITCH = load_switch()
SLEEP_MODE = 118


def coordinator(values: dict | None = None) -> Any:
    """Coordinator state for a mains-powered pan/tilt camera, without threads or cloud."""
    coord = COORDINATOR.__new__(COORDINATOR)
    coord._capabilities = {}
    coord._device = {}
    coord._iot_data = dict(values or {})
    coord._sn_num = "synthetic-camera"
    coord._device_name = "Synthetic Pet Cam"
    coord._device_category = "ipc"
    coord._is_snap = False
    coord._available = True
    coord._has_lamp = False
    coord._lamp_on = False
    coord._update_callbacks = []
    return coord


def entry(profile: str) -> SimpleNamespace:
    return SimpleNamespace(entry_id="test", data={"app_profile": profile}, async_on_unload=Mock())


async def switches(coord: Any, profile: str) -> list:
    cfg = entry(profile)
    hass = SimpleNamespace(data={SWITCH.DOMAIN: {cfg.entry_id: coord}})
    add_entities = Mock()
    await SWITCH.async_setup_entry(hass, cfg, add_entities)
    return add_entities.call_args.args[0]


def power_switch(entities: list) -> Any:
    return next(e for e in entities if isinstance(e, SWITCH.CloudEdgeMeariCameraPowerSwitch))


def sleep_switch(entities: list) -> Any:
    return next(
        e for e in entities
        if isinstance(e, SWITCH.CloudEdgeMeariIotSwitch) and e.spec_code == SLEEP_MODE
    )


class CameraPowerSwitchTests(unittest.IsolatedAsyncioTestCase):
    async def test_added_next_to_sleep_mode(self):
        entities = await switches(coordinator({SLEEP_MODE: 1}), "pettec")
        power = power_switch(entities)
        self.assertEqual(power.name if hasattr(power, "name") else power._attr_name, "Camera")
        self.assertTrue(power._attr_unique_id.endswith("_camera_power"))

    async def test_reads_sleep_mode_the_other_way_round(self):
        for value, on, privacy in ((0, True, False), (1, False, False), (2, False, True)):
            with self.subTest(value=value):
                power = power_switch(await switches(coordinator({SLEEP_MODE: value}), "pettec"))
                self.assertIs(power.is_on, on)
                self.assertEqual(power.extra_state_attributes, {"privacy_mode": privacy})

    async def test_turning_on_writes_awake_and_off_writes_sleep(self):
        coord = coordinator({SLEEP_MODE: 1})
        power = power_switch(await switches(coord, "pettec"))
        coord.set_iot_value = Mock(return_value=True)
        power.hass = SimpleNamespace(
            async_add_executor_job=AsyncMock(side_effect=lambda func, *args: func(*args))
        )
        power.async_write_ha_state = Mock()
        await power.async_turn_on()
        coord.set_iot_value.assert_called_with(SLEEP_MODE, 0)
        await power.async_turn_off()
        coord.set_iot_value.assert_called_with(SLEEP_MODE, 1)

    async def test_no_power_switch_without_sleep_mode(self):
        coord = coordinator({})
        coord.supports_iot = lambda _feature: False
        entities = await switches(coord, "pettec")
        self.assertFalse(any(isinstance(e, SWITCH.CloudEdgeMeariCameraPowerSwitch) for e in entities))

    async def test_sleep_mode_switch_starts_disabled_only_for_pettec(self):
        pettec = sleep_switch(await switches(coordinator({SLEEP_MODE: 0}), "pettec"))
        self.assertIs(pettec._attr_entity_registry_enabled_default, False)
        other = sleep_switch(await switches(coordinator({SLEEP_MODE: 0}), "cloudedge"))
        self.assertNotEqual(getattr(other, "_attr_entity_registry_enabled_default", True), False)


class CameraEntityDefaultTests(unittest.TestCase):
    def camera(self, profile: str, battery: bool) -> Any:
        coord = SimpleNamespace(
            device_uuid="uuid-1",
            device_name="Pet Cam",
            device_model="Pet Cam 360",
            is_battery_camera=battery,
        )
        return CAMERA(coord, entry(profile))

    def test_pettec_mains_camera_starts_enabled(self):
        self.assertTrue(self.camera("pettec", battery=False)._attr_entity_registry_enabled_default)

    def test_other_mains_cameras_keep_starting_disabled(self):
        self.assertFalse(self.camera("cloudedge", battery=False)._attr_entity_registry_enabled_default)

    def test_battery_cameras_start_enabled(self):
        self.assertTrue(self.camera("cloudedge", battery=True)._attr_entity_registry_enabled_default)


if __name__ == "__main__":
    unittest.main()

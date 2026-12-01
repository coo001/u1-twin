"""Printer object state for a 4-toolhead Snapmaker U1.

Nothing here was measured on a physical U1. VALUE_SOURCES lists fields and values taken from
public Snapmaker/u1-klipper files (commit 7ac453b); docs/value_sources.md is generated from it.
UNSOURCED lists simulated behaviour. Replay loads the status fields present in a recording.
"""
import copy

TOOLS = ["extruder", "extruder1", "extruder2", "extruder3"]
U1_KLIPPER_COMMIT = "7ac453b50fe6779b2ec0b759038a17da5e6d671d"

# klippy/extras/machine_state_manager.py:9-45
MAIN_IDLE, MAIN_PRINTING, MAIN_ABNORMAL = 0, 1, 7
AC_IDLE, AC_PRINT_REPLENISHING, AC_PRINT_AUTO_FEEDING = 0, 131, 133

# (object, key) -> (value, public source)
VALUE_SOURCES = [
    ("toolhead", "max_velocity", 500.0, "lava/printer.cfg:109 [printer] max_velocity"),
    ("toolhead", "max_accel", 20000.0, "lava/printer.cfg:110 [printer] max_accel"),
    ("toolhead", "square_corner_velocity", 8.0, "lava/printer.cfg:113 [printer] square_corner_velocity"),
    ("toolhead", "axis_minimum", [0.0, 0.0, -6.0, 0.0], "lava/printer.cfg:126,147,169 position_min of stepper_x/y/z"),
    ("toolhead", "axis_maximum", [271.0, 335.0, 275.0, 0.0], "lava/printer.cfg:128,149,171 position_max of stepper_x/y/z"),
    ("configfile", "settings.printer.kinematics", "corexy", "lava/printer.cfg:108"),
    ("configfile", "settings.printer.max_physical_extruder_num", 4, "lava/printer.cfg:115"),
    ("configfile", "settings.printer.max_logical_extruder_num", 32, "lava/printer.cfg:114"),
    ("configfile", "settings.extruder*.nozzle_diameter", 0.4, "lava/printer.cfg:672,837 nozzle_diameter"),
    ("configfile", "settings.extruder*.filament_diameter", 1.75, "lava/printer.cfg:673,838 filament_diameter"),
    ("configfile", "settings.extruder*.max_temp", 300.0, "lava/printer.cfg:689,854 max_temp"),
    ("configfile", "settings.heater_bed.max_temp", 100.0, "lava/printer.cfg:234 max_temp"),
    ("print_task_config", "(all 26 top-level keys, idle defaults)", "see state.py", "klippy/extras/print_task_config.py:25-63 DEFAULT_PRINT_TASK_CONFIG"),
    ("machine_state_manager", "main_state", "0 idle / 1 printing / 7 abnormal", "klippy/extras/machine_state_manager.py:9-24 MachineMainState"),
    ("machine_state_manager", "action_code", "0 idle / 131 replenishing / 133 auto feeding", "klippy/extras/machine_state_manager.py:30-45 ActionCode"),
    ("machine_state_manager", "(key names)", "main_state, action_code", "klippy/extras/machine_state_manager.py:322"),
    ("filament_detect", "(key names)", "info, state, config", "klippy/extras/filament_detect.py:293"),
    ("filament_motion_sensor e0..e3_filament", "(object names)", "4 sensors", "lava/printer.cfg:776,939,1078,1216"),
    ("filament_entangle_detect e0..e3_filament", "(object names)", "4 detectors", "lava/printer.cfg:783,946,1085,1223"),
    ("power_loss_check", "(key names)", "6 keys", "klippy/extras/power_loss_check.py:173"),
]

# Things we had to invent because no public file states them.
UNSOURCED = [
    "ambient temperature 24.0 C and every temperature curve (heaters jump to target)",
    "layer time, tool-change time and filament use per layer in the built-in scenarios",
    "filament_detect.info / .state contents (RFID tag data), power_loss_check numbers",
    "which machine_state_manager.action_code a real U1 reports during a tool change and after a runout",
    "the text of gcode responses during a print",
]


def _heater(temp=24.0, target=0.0):
    return {"temperature": temp, "target": target, "power": 0.0, "can_extrude": temp >= 170.0}


def default_print_task_config():
    """klippy/extras/print_task_config.py:25 DEFAULT_PRINT_TASK_CONFIG, copied key for key."""
    n, logical = 4, 32
    table = list(range(n)) + [0] * (logical - n)
    return {
        "filament_vendor": ["NONE"] * n, "filament_type": ["NONE"] * n, "filament_sub_type": ["NONE"] * n,
        "filament_color": [0xFFFFFFFF] * n, "filament_color_rgba": ["FFFFFFFF"] * n,
        "filament_color_multi": [{"nums": 1, "alpha": 0xFF, "mode": 0, "colors": ["FFFFFF"]} for _ in range(n)],
        "filament_official": [False] * n, "filament_sku": [0] * n, "filament_edit": [True] * n,
        "filament_exist": [False] * n, "filament_soft": [False] * n,
        "extruder_map_table": list(table), "extruders_used": [False] * n,
        "extruders_replenished": list(range(n)),
        "time_lapse_camera": False, "auto_bed_leveling": False, "flow_calibrate": False,
        "flow_calib_extruders": [True] * n, "shaper_calibrate": False,
        "auto_replenish_filament": True, "replenish_ignore_color": False,
        "filament_entangle_detect": False, "filament_entangle_sen": "medium",
        "end_led_turn_off": False, "end_unload_filament": [False] * n,
        "reprint_info": {"auto_bed_leveling": False, "flow_calibrate": False,
                         "flow_calib_extruders": [True] * n, "time_lapse_camera": False,
                         "extruder_map_table": list(table), "extruders_used": [False] * n,
                         "end_unload_filament": [False] * n},
    }


def initial_objects(gcodes_path="gcodes"):
    ext_cfg = {"nozzle_diameter": 0.4, "filament_diameter": 1.75, "max_temp": 300.0, "min_temp": 0.0}
    settings = {"printer": {"kinematics": "corexy", "max_velocity": 500.0, "max_accel": 20000.0,
                            "max_z_velocity": 30.0, "max_z_accel": 500.0, "square_corner_velocity": 8.0,
                            "max_logical_extruder_num": 32, "max_physical_extruder_num": 4},
                "heater_bed": {"max_temp": 100.0, "min_temp": 0.0},
                "virtual_sdcard": {"path": gcodes_path}}
    for t in TOOLS:
        settings[t] = dict(ext_cfg)
    objs = {
        "webhooks": {"state": "ready", "state_message": "Printer is ready"},
        "print_stats": {"filename": "", "total_duration": 0.0, "print_duration": 0.0,
                        "filament_used": 0.0, "state": "standby", "message": "",
                        "info": {"total_layer": None, "current_layer": None}},
        "virtual_sdcard": {"file_path": None, "progress": 0.0, "is_active": False,
                           "file_position": 0, "file_size": 0},
        "display_status": {"progress": 0.0, "message": None},
        "pause_resume": {"is_paused": False},
        "idle_timeout": {"state": "Idle", "printing_time": 0.0},
        "exclude_object": {"objects": [], "excluded_objects": [], "current_object": None},
        "toolhead": {"homed_axes": "", "extruder": "extruder", "position": [0.0, 0.0, 0.0, 0.0],
                     "print_time": 0.0, "max_velocity": 500.0, "max_accel": 20000.0,
                     "square_corner_velocity": 8.0,
                     "axis_minimum": [0.0, 0.0, -6.0, 0.0], "axis_maximum": [271.0, 335.0, 275.0, 0.0]},
        "gcode_move": {"speed_factor": 1.0, "extrude_factor": 1.0, "absolute_coordinates": True,
                       "gcode_position": [0.0, 0.0, 0.0, 0.0], "position": [0.0, 0.0, 0.0, 0.0]},
        "heater_bed": _heater(),
        "fan": {"speed": 0.0, "rpm": None},
        "configfile": {"config": {"virtual_sdcard": {"path": gcodes_path}, "printer": {"kinematics": "corexy"}},
                       "settings": settings, "save_config_pending": False},
        # U1-only objects
        "print_task_config": default_print_task_config(),
        "machine_state_manager": {"main_state": MAIN_IDLE, "action_code": AC_IDLE},
        "filament_detect": {"info": [{} for _ in TOOLS], "state": [0, 0, 0, 0], "config": {}},
        "power_loss_check": {"initialized": True, "high_level_tick": 0, "low_level_tick": 0,
                             "voltage_type": 0, "power_loss_flag": False, "duty_percent": 0},
    }
    for i, name in enumerate(TOOLS):
        objs[name] = _heater()
        objs["filament_motion_sensor e%d_filament" % i] = {"filament_detected": True, "enabled": True}
        objs["filament_entangle_detect e%d_filament" % i] = {"detect_factor": 1.0}
    return objs


class PrinterState:
    """Holds objects and reports which keys changed since the last poll."""

    def __init__(self, objects=None, gcodes_path="gcodes"):
        self.gcodes_path = gcodes_path
        self.objects = objects if objects is not None else initial_objects(gcodes_path)
        self._sent = {}

    def names(self):
        return sorted(self.objects)

    def query(self, wanted):
        out = {}
        for name, keys in (wanted or {}).items():
            obj = self.objects.get(name)
            if obj is None:
                continue
            out[name] = copy.deepcopy(obj if not keys else {k: obj[k] for k in keys if k in obj})
        return out

    def diff(self, sub_id, wanted):
        """Klippy sends only changed keys to a subscriber; do the same."""
        cur = self.query(wanted)
        prev = self._sent.setdefault(sub_id, {})
        changed = {}
        for name, vals in cur.items():
            d = {k: v for k, v in vals.items() if prev.get(name, {}).get(k) != v}
            if d:
                changed[name] = d
        self._sent[sub_id] = cur
        return changed

    def update(self, name, **vals):
        self.objects.setdefault(name, {}).update(vals)

    def unsubscribe(self, sub_id):
        self._sent.pop(sub_id, None)

    def reset(self):
        self.objects.clear()
        self.objects.update(initial_objects(self.gcodes_path))

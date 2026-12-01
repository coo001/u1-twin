"""Scenarios: a list of (seconds from start, object name, values, optional gcode response).

State values (object names, key names, state codes, limits) come from public u1-klipper files,
see state.VALUE_SOURCES. Timings and filament amounts are NOT from a U1 (state.UNSOURCED): they
are short on purpose so a test run takes seconds. Replay uses the fields present in a recording.
"""
from .state import (TOOLS, MAIN_PRINTING, MAIN_IDLE, MAIN_ABNORMAL, AC_IDLE, default_print_task_config)

FILAMENTS = [("PLA", "FFFFFFFF"), ("PLA", "FF2D2DFF"), ("PLA", "2D6BFFFF"), ("PLA", "1A1A1AFF")]


def _task_config():
    cfg = default_print_task_config()
    cfg["filament_type"] = [f[0] for f in FILAMENTS]
    cfg["filament_color_rgba"] = [f[1] for f in FILAMENTS]
    cfg["filament_color"] = [int(f[1], 16) for f in FILAMENTS]
    cfg["filament_color_multi"] = [{"nums": 1, "alpha": 0xFF, "mode": 0, "colors": [f[1][:6]]} for f in FILAMENTS]
    cfg["filament_exist"] = [True] * 4
    cfg["extruders_used"] = [True] * 4
    cfg["reprint_info"]["extruders_used"] = [True] * 4
    return cfg


def loaded_filament():
    """Only what is loaded in the machine (type, colour, present). The head map and the used
    heads belong to the job and are left as the app set them."""
    cfg = _task_config()
    return {k: v for k, v in cfg.items() if k.startswith("filament_") and k in (
        "filament_type", "filament_color", "filament_color_rgba", "filament_color_multi", "filament_exist")}


def _print_job(layers=12, layer_s=1.0, fname="twin_4color_cube.gcode", file_size=120000, tools=None,
               task_config=None, gcode_bounds=None):
    tools = tools or TOOLS
    gcode_start, gcode_end = gcode_bounds if gcode_bounds is not None else (0, file_size)
    steps = [(0.0, "print_task_config", _task_config() if task_config is None else task_config, None),
             (0.0, "machine_state_manager", {"main_state": MAIN_PRINTING, "action_code": AC_IDLE}, None),
             (0.0, "print_stats", {"filename": fname, "state": "printing"}, None),
             (0.0, "virtual_sdcard", {"file_path": "gcodes/" + fname, "is_active": True,
                                     "file_size": file_size, "file_position": gcode_start}, None),
             (0.0, "idle_timeout", {"state": "Printing"}, None),
             (0.0, "heater_bed", {"target": 60.0, "temperature": 60.0}, None),
             (0.0, "toolhead", {"homed_axes": "xyz"}, None)]
    for t in TOOLS:
        steps.append((0.0, t, {"target": 220.0, "temperature": 220.0, "can_extrude": True}, None))
    # Keep the scenario queue bounded for slicer files with many layers.
    stride = max(1, (layers + 999) // 1000)
    for n in (*range(1, layers, stride), layers):
        at = n * layer_s
        tool = tools[n % len(tools)]
        prog = round(n / layers, 4)
        steps += [(at, "toolhead", {"extruder": tool}, "// tool change -> T%d" % TOOLS.index(tool)),
                  (at, "print_stats", {"print_duration": at, "total_duration": at,
                                       "filament_used": round(n * 41.5, 1),
                                       "info": {"total_layer": layers, "current_layer": n}}, None),
                  (at, "virtual_sdcard", {"progress": prog,
                                        "file_position": gcode_start + int((gcode_end - gcode_start) * prog)}, None),
                  (at, "display_status", {"progress": prog}, None)]
    return steps, layers * layer_s


def idle(layer_s=1.0, **job):
    return []


def print_4color(layer_s=1.0, **job):
    steps, end = _print_job(layer_s=layer_s, **job)
    steps += [(end + layer_s, "print_stats", {"state": "complete"}, "// print complete"),
              (end + layer_s, "virtual_sdcard", {"is_active": False}, None),
              (end + layer_s, "machine_state_manager", {"main_state": MAIN_IDLE, "action_code": AC_IDLE}, None),
              (end + layer_s, "idle_timeout", {"state": "Ready"}, None)]
    return steps


def filament_runout(layer_s=1.0, **job):
    steps, _ = _print_job(layer_s=layer_s, **job)
    cut = 5 * layer_s + 0.5
    steps = [s for s in steps if s[0] < cut]
    exist = [True, True, False, True]
    steps += [(cut, "filament_motion_sensor e2_filament", {"filament_detected": False}, "!! filament runout on e2"),
              (cut, "print_task_config", {"filament_exist": exist}, None),
              (cut, "pause_resume", {"is_paused": True}, None),
              (cut, "print_stats", {"state": "paused"}, "// print paused")]
    return steps


def klippy_shutdown(layer_s=1.0, **job):
    steps, _ = _print_job(layer_s=layer_s, **job)
    cut = 3 * layer_s + 0.5
    steps = [s for s in steps if s[0] < cut]
    steps += [(cut, "webhooks", {"state": "shutdown", "state_message": "Twin scenario: MCU shutdown (simulated)"},
               "!! shutdown (simulated)"),
              (cut, "machine_state_manager", {"main_state": MAIN_ABNORMAL}, None),
              (cut, "print_stats", {"state": "error", "message": "simulated shutdown"}, None)]
    return steps


SCENARIOS = {"idle": idle, "print_4color": print_4color,
             "filament_runout": filament_runout, "klippy_shutdown": klippy_shutdown}

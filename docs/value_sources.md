# Where the twin's values come from

The table cites public files in `Snapmaker/u1-klipper` at commit `7ac453b`. The firmware-source test checks selected printer configuration lines and compares the full print task defaults.

| object | key | value | public source |
|---|---|---|---|
| `toolhead` | max_velocity | 500.0 | `lava/printer.cfg:109 [printer] max_velocity` |
| `toolhead` | max_accel | 20000.0 | `lava/printer.cfg:110 [printer] max_accel` |
| `toolhead` | square_corner_velocity | 8.0 | `lava/printer.cfg:113 [printer] square_corner_velocity` |
| `toolhead` | axis_minimum | [0.0, 0.0, -6.0, 0.0] | `lava/printer.cfg:126,147,169 position_min of stepper_x/y/z` |
| `toolhead` | axis_maximum | [271.0, 335.0, 275.0, 0.0] | `lava/printer.cfg:128,149,171 position_max of stepper_x/y/z` |
| `configfile` | settings.printer.kinematics | corexy | `lava/printer.cfg:108` |
| `configfile` | settings.printer.max_physical_extruder_num | 4 | `lava/printer.cfg:115` |
| `configfile` | settings.printer.max_logical_extruder_num | 32 | `lava/printer.cfg:114` |
| `configfile` | settings.extruder*.nozzle_diameter | 0.4 | `lava/printer.cfg:672,837 nozzle_diameter` |
| `configfile` | settings.extruder*.filament_diameter | 1.75 | `lava/printer.cfg:673,838 filament_diameter` |
| `configfile` | settings.extruder*.max_temp | 300.0 | `lava/printer.cfg:689,854 max_temp` |
| `configfile` | settings.heater_bed.max_temp | 100.0 | `lava/printer.cfg:234 max_temp` |
| `print_task_config` | (all 26 top-level keys, idle defaults) | see state.py | `klippy/extras/print_task_config.py:25-63 DEFAULT_PRINT_TASK_CONFIG` |
| `machine_state_manager` | main_state | 0 idle / 1 printing / 7 abnormal | `klippy/extras/machine_state_manager.py:9-24 MachineMainState` |
| `machine_state_manager` | action_code | 0 idle / 131 replenishing / 133 auto feeding | `klippy/extras/machine_state_manager.py:30-45 ActionCode` |
| `machine_state_manager` | (key names) | main_state, action_code | `klippy/extras/machine_state_manager.py:322` |
| `filament_detect` | (key names) | info, state, config | `klippy/extras/filament_detect.py:293` |
| `filament_motion_sensor e0..e3_filament` | (object names) | 4 sensors | `lava/printer.cfg:776,939,1078,1216` |
| `filament_entangle_detect e0..e3_filament` | (object names) | 4 detectors | `lava/printer.cfg:783,946,1085,1223` |
| `power_loss_check` | (key names) | 6 keys | `klippy/extras/power_loss_check.py:173` |

## Simulated values and behaviour

- ambient temperature 24.0 C and every temperature curve (heaters jump to target)
- layer time, tool-change time and filament use per layer in the built-in scenarios
- filament_detect.info / .state contents (RFID tag data), power_loss_check numbers
- which machine_state_manager.action_code a real U1 reports during a tool change and after a runout
- the text of gcode responses during a print

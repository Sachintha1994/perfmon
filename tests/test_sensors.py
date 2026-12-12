"""Parsing of LibreHardwareMonitor's data.json into temps, GPUs, power, battery and drive health."""
import server


def hw(text, icon, *sensors):
    return {"Text": text, "HardwareId": f"/{icon}/0", "ImageURL": f"images_icon/{icon}.png",
            "Children": [{"Text": typ, "Children": [{"Text": n, "Type": typ, "Value": v, "Max": v,
                                                       "SensorId": f"/{icon}/{typ}/{i}"}
                                                      for i, (n, v) in enumerate(items)]}
                         for typ, items in sensors]}


LHM = {"Text": "Sensor", "Children": [{"Text": "PC", "Children": [
    hw("Intel Core i7", "cpu",
       ("Temperature", [("CPU Package", "71.0 °C"), ("Core #1", "68,5 °C"), ("Core #1 Distance to TjMax", "31.0 °C")]),
       ("Clock", [("Core #1", "3,000.0 MHz"), ("Core #2", "2,000.0 MHz"), ("Bus Speed", "100.0 MHz")]),
       ("Power", [("CPU Package", "15.2 W"), ("CPU Cores", "9.1 W")])),
    hw("NVIDIA GeForce RTX 3050", "nvidia",
       ("Temperature", [("GPU Core", "55.0 °C")]),
       ("Load", [("GPU Core", "40.0 %")]),
       ("SmallData", [("GPU Memory Used", "1,024.0 MB"), ("GPU Memory Total", "4,096.0 MB")]),
       ("Power", [("GPU Package", "30.0 W")])),
    hw("Intel UHD Graphics", "intel",
       ("Load", [("D3D 3D", "12.0 %"), ("D3D Video Decode", "30.0 %")]),
       ("SmallData", [("D3D Shared Memory Used", "500.0 MB"), ("D3D Shared Memory Total", "8,000.0 MB")])),
    hw("Samsung SSD 980", "hdd",
       ("Temperature", [("Composite Temperature", "45.0 °C"), ("Warning Temperature", "82.0 °C"),
                        ("Critical Temperature", "85.0 °C")]),
       ("Level", [("Available Spare", "100.0 %"), ("Available Spare Threshold", "10.0 %"),
                  ("Percentage Used", "60.0 %"), ("Life", "40.0 %")])),
    hw("Battery", "battery",
       ("Level", [("Charge Level", "80.0 %"), ("Degradation Level", "12.0 %")]),
       ("Power", [("Discharge Rate", "9.5 W")]),
       ("TimeSpan", [("Remaining Time (Estimated)", "1:45:49")])),
]}]}


def test_parse_temp():
    assert server._parse_temp("65.0 °C") == 65.0
    assert server._parse_temp("65,5 °C") == 65.5
    assert server._parse_temp("212.0 °F") == 100.0
    assert server._parse_temp("") is None and server._parse_temp(None) is None


def test_num_and_timespan():
    assert server._num("1,054.2 MB") == 1054.2
    assert server._num("NaN %") is None
    assert server._num("abc") is None
    assert server._timespan("1:45:49") == 6349
    assert server._timespan("x") is None


def test_hardware_details():
    d = server.hardware_details(LHM)
    nv, igpu = d["gpus"]
    assert nv["load"] == 40 and nv["mem_total"] == 4096 and not nv["integrated"]
    assert igpu["load"] == 30 and igpu["integrated"] and igpu["mem_shared"]  # busiest D3D engine
    assert d["power"]["cpu"] == 15.2 and d["power"]["gpu"] == 30
    assert d["cpu_clock"] == 2500  # average of core clocks, bus speed ignored
    assert d["tjmax_dist"] == 31
    (drive,) = d["drives"]
    assert drive["status"] == "Fair" and drive["warn"] == 82
    b = d["battery_hw"]
    assert not b["charging"] and b["rate"] == 9.5 and b["wear"] == 12 and b["time_left"] == 6349


def test_drive_critical_when_spare_below_threshold():
    data = {"Children": [hw("SSD", "hdd", ("Level", [("Available Spare", "5.0 %"),
                                                    ("Available Spare Threshold", "10.0 %"), ("Life", "90.0 %")]))]}
    assert server.hardware_details(data)["drives"][0]["status"] == "Critical"


def test_thermals_read_picks_preferred_sensors():
    t = server.Thermals.__new__(server.Thermals)  # skip the polling thread
    t.ok, t._data, t._at = False, LHM, server.time.monotonic()
    r = t.read()
    assert r["source"] == "lhm" and t.ok
    assert r["cpu"] == 71.0 and r["gpu"] == 55.0 and r["disk"] == 45.0
    names = {s["name"] for s in r["sensors"]}
    assert "Core #1 Distance to TjMax" not in names and "Warning Temperature" not in names
    ssd = next(s for s in r["sensors"] if s["kind"] == "disk")
    assert ssd["limits"] == {"warn": 82.0, "crit": 85.0}


def test_thermals_stale_data_falls_back_to_nvidia():
    t = server.Thermals.__new__(server.Thermals)
    t.ok, t._data, t._at = True, LHM, server.time.monotonic() - 999
    r = t.read({"name": "RTX", "util": 5.0, "mem_used": 1.0, "mem_total": 2.0, "temp": 60.0})
    assert not t.ok and r["source"] == "nvidia" and r["gpu"] == 60.0

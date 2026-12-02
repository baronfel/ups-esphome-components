"""Host-side regression tests for UPS reports and USB device descriptors."""

import os
import shutil
import subprocess

import pytest


def _method(source, signature):
    body = source.split(signature, 1)[1].split("\n}\n", 1)[0]
    return signature + body + "\n}\n"


def _compile_and_run(workspace_root, tmp_path, source):
    compiler = shutil.which("g++") or shutil.which("clang++")
    if compiler is None:
        pytest.skip("A host C++ compiler is required")
    cpp = tmp_path / "regression.cpp"
    executable = tmp_path / "regression.exe"
    cpp.write_text(source, encoding="utf-8")
    flags = [] if os.name == "nt" else ["-pthread"]
    result = subprocess.run(
        [compiler, "-std=c++17", *flags, "-I", str(workspace_root / "components" / "ups_hid"),
         str(cpp), "-o", str(executable)],
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    result = subprocess.run([str(executable)], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr


def test_cyberpower_test_result_and_overload(workspace_root, tmp_path):
    source = (workspace_root / "components" / "ups_hid" / "protocol_cyberpower.cpp").read_text(
        encoding="utf-8"
    )
    signatures = [
        "void CyberPowerProtocol::parse_test_result_report(const HidReport &report, UpsData &data) {",
        "void CyberPowerProtocol::read_missing_dynamic_values(UpsData &data) {",
        "void CyberPowerProtocol::parse_overload_report(const HidReport &report, UpsData &data) {",
    ]
    harness = r"""
#include "data_composite.h"
#include <cassert>
#include <vector>

#define ESP_LOGD(...) ((void) 0)
#define ESP_LOGI(...) ((void) 0)
#define ESP_LOGW(...) ((void) 0)
using namespace esphome::ups_hid;

struct HidReport { std::vector<uint8_t> data; };
struct CyberPowerProtocol {
  bool read_hid_report(uint8_t, HidReport &) { return false; }
  void parse_battery_capacity_limits_report(const HidReport &, UpsData &) {}
  void parse_battery_chemistry_report(const HidReport &, UpsData &) {}
  void parse_manufacturing_date_report(const HidReport &, UpsData &) {}
  void parse_test_result_report(const HidReport &, UpsData &);
  void read_missing_dynamic_values(UpsData &);
  void parse_overload_report(const HidReport &, UpsData &);
};

METHODS

int main() {
  CyberPowerProtocol protocol;
  for (const auto &test_case : {
      std::pair<uint8_t, const char *>{1, test::RESULT_DONE_PASSED},
      {3, test::RESULT_DONE_ERROR},
      {5, test::RESULT_IN_PROGRESS},
      {6, test::RESULT_NO_TEST},
  }) {
    UpsData data;
    protocol.parse_test_result_report(HidReport{{0x14, test_case.first}}, data);
    protocol.read_missing_dynamic_values(data);
    assert(data.test.ups_test_result == test_case.second);
  }
  UpsData missing;
  protocol.read_missing_dynamic_values(missing);
  assert(missing.test.ups_test_result == test::RESULT_NO_TEST);
  UpsData short_report;
  protocol.parse_test_result_report(HidReport{{0x14}}, short_report);
  protocol.read_missing_dynamic_values(short_report);
  assert(short_report.test.ups_test_result == test::RESULT_ERROR_READING);

  UpsData power;
  power.power.load_percent = 20;
  protocol.parse_overload_report(HidReport{{0x17, 1}}, power);
  assert(power.power.is_overloaded());
  power.power.status = status::ONLINE;
  assert(power.power.is_overloaded());
  protocol.parse_overload_report(HidReport{{0x17, 0}}, power);
  assert(!power.power.is_overloaded());
  power.power.load_percent = 96;
  assert(power.power.is_overloaded());
  power.reset();
  assert(!power.power.is_overloaded());
}
"""
    harness = harness.replace("METHODS", "\n".join(_method(source, sig) for sig in signatures))
    _compile_and_run(workspace_root, tmp_path, harness)


def test_binary_sensors_publish_reported_status(workspace_root, tmp_path):
    component = (workspace_root / "components" / "ups_hid" / "ups_hid.cpp").read_text(
        encoding="utf-8"
    )
    apc = (workspace_root / "components" / "ups_hid" / "protocol_apc.cpp").read_text(
        encoding="utf-8"
    )
    generic = (workspace_root / "components" / "ups_hid" / "protocol_generic.cpp").read_text(
        encoding="utf-8"
    )
    apc_constants = "\n".join(
        line for line in apc.splitlines() if line.startswith("static const uint8_t APC_")
    )
    methods = "\n".join([
        _method(component, "void UpsHidComponent::update_sensors() {"),
        _method(apc, "void ApcReportParser::parse_present_status_report(const HidReport &report, UpsData &data) {"),
        _method(apc, "void ApcHidProtocol::read_missing_dynamic_values(UpsData &data) {"),
        _method(generic, "void GenericHidProtocol::parse_present_status(uint8_t *data, size_t len, UpsData &ups_data)\n{"),
    ])
    harness = r"""
#include "data_composite.h"
#include <cassert>
#include <mutex>
#include <unordered_map>
#include <vector>

#define USE_BINARY_SENSOR
#define ESP_LOGD(...) ((void) 0)
#define ESP_LOGI(...) ((void) 0)
#define ESP_LOGW(...) ((void) 0)
#define ESP_LOGV(...) ((void) 0)
#define ESP_LOGVV(...) ((void) 0)
using namespace esphome::ups_hid;
APC_CONSTANTS

namespace binary_sensor {
struct BinarySensor {
  bool value{false};
  void publish_state(bool state) { value = state; }
};
}
struct UpsHidComponent {
  UpsData ups_data_;
  std::mutex data_mutex_;
  std::unordered_map<std::string, binary_sensor::BinarySensor *> binary_sensors_;
  std::vector<int> delay_numbers_;
  void update_sensors();
};
struct HidReport { std::vector<uint8_t> data; };
struct ApcReportParser {
  static void parse_present_status_report(const HidReport &, UpsData &);
};
#define STUB_PARSE(name) void name(const HidReport &, UpsData &) {}
struct ApcHidProtocol {
  bool read_hid_report(uint8_t, HidReport &) { return false; }
  STUB_PARSE(parse_battery_voltage_nominal_report)
  STUB_PARSE(parse_battery_voltage_actual_report)
  STUB_PARSE(parse_input_voltage_nominal_report)
  STUB_PARSE(parse_input_transfer_limits_report)
  STUB_PARSE(parse_battery_runtime_low_report)
  STUB_PARSE(parse_ups_delay_shutdown_report)
  STUB_PARSE(parse_ups_delay_reboot_report)
  STUB_PARSE(parse_battery_chemistry_report)
  STUB_PARSE(parse_test_result_report)
  void parse_manufacture_date_report(const HidReport &, UpsData &, bool) {}
  void parse_battery_charge_threshold_report(const HidReport &, UpsData &, bool) {}
  void read_missing_dynamic_values(UpsData &);
};
struct Parent { float get_fallback_nominal_voltage() { return 120; } };
struct GenericHidProtocol {
  Parent *parent_;
  void parse_present_status(uint8_t *, size_t, UpsData &);
};

METHODS

int main() {
  binary_sensor::BinarySensor online, on_battery, charging, overload, fault;
  UpsHidComponent component;
  component.binary_sensors_ = {
    {"online", &online}, {"on_battery", &on_battery}, {"charging", &charging},
    {"overload", &overload}, {"fault", &fault}
  };
  ApcHidProtocol apc;
  auto &data = component.ups_data_;
  data.battery.level = 94;
  data.power.input_voltage = 120;
  data.power.load_percent = 20;
  ApcReportParser::parse_present_status_report(HidReport{{0x01, 0x0d, 0x01}}, data);
  apc.read_missing_dynamic_values(data);
  component.update_sensors();
  assert(data.battery.status == battery_status::CHARGING);
  assert(online.value && !on_battery.value && charging.value && overload.value);

  data.reset();
  data.battery.level = 50;
  data.power.input_voltage = 120;
  ApcReportParser::parse_present_status_report(HidReport{{0x01, 0x0c, 0x00}}, data);
  apc.read_missing_dynamic_values(data);
  component.update_sensors();
  assert(online.value && !charging.value && !overload.value);

  data.reset();
  data.battery.level = 50;
  ApcReportParser::parse_present_status_report(HidReport{{0x01, 0x0a, 0x00}}, data);
  component.update_sensors();
  assert(!online.value && on_battery.value && !charging.value);

  data.reset();
  data.battery.level = 50;
  data.power.input_voltage = 120;
  data.power.input_transfer_low = 121;
  data.power.load_percent = 95;
  apc.read_missing_dynamic_values(data);
  component.update_sensors();
  assert(data.battery.status == battery_status::GOOD);
  assert(online.value && charging.value && fault.value && !overload.value);
  data.power.load_percent = 95.1f;
  component.update_sensors();
  assert(overload.value);

  data.reset();
  Parent parent;
  GenericHidProtocol generic{&parent};
  uint8_t generic_status[] = {0x16, 0x20};
  generic.parse_present_status(generic_status, sizeof(generic_status), data);
  data.power.status = status::ONLINE;
  data.power.load_percent = 10;
  component.update_sensors();
  assert(overload.value);

  data.reset();
  data.battery.level = 80;
  data.power.input_voltage = 120;
  uint8_t fault_status[] = {0x16, 0x40};
  generic.parse_present_status(fault_status, sizeof(fault_status), data);
  component.update_sensors();
  assert(fault.value);
  data.reset();
  data.battery.level = 80;
  data.power.input_voltage = 120;
  component.update_sensors();
  assert(!fault.value);
}
"""
    harness = harness.replace("APC_CONSTANTS", apc_constants).replace("METHODS", methods)
    _compile_and_run(workspace_root, tmp_path, harness)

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


def test_device_strings_follow_descriptor_indices(workspace_root, tmp_path):
    root = workspace_root / "components" / "ups_hid"
    component = (root / "ups_hid.cpp").read_text(encoding="utf-8")
    apc = (root / "protocol_apc.cpp").read_text(encoding="utf-8")
    cyberpower = (root / "protocol_cyberpower.cpp").read_text(encoding="utf-8")
    cyberpower_header = (root / "protocol_cyberpower.h").read_text(encoding="utf-8")
    apc_constants = "\n".join(
        line for line in apc.splitlines() if line.startswith("static const uint8_t APC_")
    )
    cyberpower_constants = "\n".join(
        line for line in cyberpower_header.splitlines()
        if line.strip().startswith("static const uint8_t ")
    )
    methods = "\n".join([
        _method(component, "esp_err_t UpsHidComponent::get_string_descriptor(uint8_t string_index, std::string& result) {"),
        _method(component, "UsbStringDescriptorIndices UpsHidComponent::get_string_descriptor_indices() const {"),
        _method(apc, "bool ApcHidProtocol::read_data(UpsData &data) {"),
        _method(apc, "void ApcHidProtocol::parse_firmware_version_report(const HidReport &report, UpsData &data) {"),
        _method(cyberpower, "bool CyberPowerProtocol::read_data(UpsData &data) {"),
        _method(cyberpower, "void CyberPowerProtocol::parse_firmware_version_report(const HidReport &report, UpsData &data) {"),
        _method(cyberpower, "std::string CyberPowerProtocol::clean_firmware_string(const std::string &raw_firmware) {"),
    ])
    harness = r"""
#include "data_composite.h"
#include <algorithm>
#include <cassert>
#include <cctype>
#include <cstdio>
#include <map>
#include <vector>

#define ESP_LOGD(...) ((void) 0)
#define ESP_LOGI(...) ((void) 0)
#define ESP_LOGW(...) ((void) 0)
#define ESP_LOGV(...) ((void) 0)
using namespace esphome::ups_hid;
using esp_err_t = int;
constexpr int ESP_OK = 0, ESP_ERR_NOT_FOUND = 1, ESP_ERR_INVALID_STATE = 2;
struct UsbStringDescriptorIndices { uint8_t manufacturer, product, serial; };
APC_CONSTANTS

struct FakeTransport {
  UsbStringDescriptorIndices indices{};
  std::map<uint8_t, std::string> strings;
  std::vector<uint8_t> requested;
  UsbStringDescriptorIndices get_string_descriptor_indices() const { return indices; }
  esp_err_t get_string_descriptor(uint8_t index, std::string &result) {
    requested.push_back(index);
    auto it = strings.find(index);
    if (it == strings.end()) return ESP_ERR_NOT_FOUND;
    result = it->second;
    return ESP_OK;
  }
};
struct UpsHidComponent {
  FakeTransport *transport_;
  esp_err_t get_string_descriptor(uint8_t, std::string &);
  esp_err_t usb_get_string_descriptor(uint8_t index, std::string &result) {
    return get_string_descriptor(index, result);
  }
  UsbStringDescriptorIndices get_string_descriptor_indices() const;
};
struct HidReport { std::vector<uint8_t> data; };
#define STUB_PARSE(name) void name(const HidReport &, UpsData &) {}
struct ApcHidProtocol {
  UpsHidComponent *parent_;
  std::string serial_from_hid;
  std::string rated_model;
  bool read_hid_report(uint8_t id, HidReport &) { return id == APC_REPORT_ID_POWER_SUMMARY; }
  STUB_PARSE(parse_power_summary_report)
  STUB_PARSE(parse_present_status_report)
  STUB_PARSE(parse_apc_status_report)
  STUB_PARSE(parse_input_voltage_report)
  STUB_PARSE(parse_load_report)
  STUB_PARSE(parse_voltage_report)
  void read_frequency_data(UpsData &) {}
  void read_device_information(UpsData &data) { data.device.serial_number = serial_from_hid; }
  void read_missing_dynamic_values(UpsData &) {}
  void detect_nominal_power_rating(const std::string &model, UpsData &) { rated_model = model; }
  void parse_firmware_version_report(const HidReport &, UpsData &);
  bool read_data(UpsData &);
};
struct CyberPowerProtocol {
  UpsHidComponent *parent_;
  CYBERPOWER_CONSTANTS
  bool read_hid_report(uint8_t id, HidReport &) { return id == BATTERY_CAPACITY_REPORT_ID; }
  STUB_PARSE(parse_battery_capacity_report)
  STUB_PARSE(parse_battery_runtime_report)
  STUB_PARSE(parse_present_status_report)
  STUB_PARSE(parse_input_voltage_report)
  STUB_PARSE(parse_output_voltage_report)
  STUB_PARSE(parse_load_percent_report)
  STUB_PARSE(parse_battery_voltage_report)
  STUB_PARSE(parse_battery_voltage_nominal_report)
  STUB_PARSE(parse_input_voltage_nominal_report)
  STUB_PARSE(parse_input_transfer_report)
  STUB_PARSE(parse_delay_shutdown_report)
  STUB_PARSE(parse_delay_start_report)
  STUB_PARSE(parse_realpower_nominal_report)
  STUB_PARSE(parse_input_sensitivity_report)
  STUB_PARSE(parse_overload_report)
  STUB_PARSE(parse_beeper_status_report)
  STUB_PARSE(parse_serial_number_report)
  void parse_firmware_version_report(const HidReport &, UpsData &);
  std::string clean_firmware_string(const std::string &);
  STUB_PARSE(parse_test_result_report)
  void read_frequency_data(UpsData &) {}
  void read_missing_dynamic_values(UpsData &) {}
  bool read_data(UpsData &);
};

METHODS

int main() {
  for (auto indices : {UsbStringDescriptorIndices{1, 2, 3}, {3, 1, 2}, {7, 8, 9}}) {
    FakeTransport transport;
    transport.indices = indices;
    transport.strings = {
      {indices.manufacturer, "American Power Conversion"},
      {indices.product, "Back-UPS XS 1500M FW:947.d13 .D USB FW:d13"},
      {indices.serial, "serial-value"},
      {10, "947.d13 .D"},
    };
    UpsHidComponent parent{&transport};
    ApcHidProtocol apc{&parent};
    UpsData data;
    assert(apc.read_data(data));
    assert(data.device.manufacturer == "American Power Conversion");
    assert(data.device.model == "Back-UPS XS 1500M");
    assert(apc.rated_model == "Back-UPS XS 1500M");
    assert(data.device.serial_number == "serial-value");
    assert(transport.requested == std::vector<uint8_t>({indices.manufacturer, indices.product, indices.serial}));

    transport.requested.clear();
    apc.parse_firmware_version_report(HidReport{{0, indices.manufacturer}}, data);
    assert(data.device.firmware_version == "FW:947.d13");
    assert(data.device.firmware_aux == "d13");
    assert(transport.requested == std::vector<uint8_t>({indices.product}));

    transport.requested.clear();
    apc.parse_firmware_version_report(HidReport{{0, 10}}, data);
    assert(data.device.firmware_version == "947.d13 .D");
    assert(transport.requested == std::vector<uint8_t>({10}));

    transport.requested.clear();
    apc.serial_from_hid = "hid-serial";
    UpsData hid_serial;
    assert(apc.read_data(hid_serial));
    assert(hid_serial.device.serial_number == "hid-serial");
    assert(transport.requested == std::vector<uint8_t>({indices.manufacturer, indices.product}));

    transport.strings[indices.manufacturer] = "CyberPower";
    transport.strings[indices.product] = "CP1500";
    transport.requested.clear();
    CyberPowerProtocol cyberpower{&parent};
    UpsData cyber_data;
    assert(cyberpower.read_data(cyber_data));
    assert(cyber_data.device.manufacturer == "CyberPower");
    assert(cyber_data.device.model == "CP1500");
    assert(cyber_data.device.serial_number == "serial-value");
    assert(transport.requested == std::vector<uint8_t>({indices.manufacturer, indices.product, indices.serial}));
  }

  FakeTransport absent;
  UpsHidComponent parent{&absent};
  ApcHidProtocol apc{&parent};
  UpsData data;
  assert(apc.read_data(data));
  assert(data.device.manufacturer.empty() && data.device.model.empty() && data.device.serial_number.empty());
  assert(absent.requested.empty());
  std::string stale = "stale";
  assert(parent.get_string_descriptor(0, stale) == ESP_ERR_NOT_FOUND && stale.empty());

  absent.indices = {1, 2, 3};
  absent.strings = {{2, "Back-UPS XS 1500M"}, {3, "serial-value"}};
  assert(apc.read_data(data));
  assert(data.device.manufacturer.empty() && data.device.model == "Back-UPS XS 1500M");

  FakeTransport cyber_strings;
  cyber_strings.indices = {5, 4, 6};
  cyber_strings.strings = {{4, "CP1500"}, {5, "CyberPower"}, {6, "CR-serial"}, {8, "CR-123"}};
  UpsHidComponent cyber_parent{&cyber_strings};
  CyberPowerProtocol cyberpower{&cyber_parent};
  UpsData cyber_data;
  cyberpower.parse_firmware_version_report(HidReport{{0x1b, 4}}, cyber_data);
  assert(cyber_data.device.firmware_version.empty() && cyber_strings.requested.empty());
  cyberpower.parse_firmware_version_report(HidReport{{0x1b, 8}}, cyber_data);
  assert(cyber_data.device.firmware_version == "CR-123");
  assert(cyber_strings.requested == std::vector<uint8_t>({8}));

  cyber_strings.indices = {1, 2, 3};
  cyber_strings.strings[4] = "CR-456";
  cyber_strings.requested.clear();
  cyberpower.parse_firmware_version_report(HidReport{{0x1b, 0}}, cyber_data);
  assert(cyber_data.device.firmware_version == "CR-456");
  assert(cyber_strings.requested == std::vector<uint8_t>({4}));
}
"""
    harness = (harness.replace("APC_CONSTANTS", apc_constants)
               .replace("CYBERPOWER_CONSTANTS", cyberpower_constants)
               .replace("METHODS", methods))
    _compile_and_run(workspace_root, tmp_path, harness)


def test_usb_descriptor_indices_reset_on_disconnect(workspace_root, tmp_path):
    root = workspace_root / "components" / "ups_hid"
    transport = (root / "transport_esp32.cpp").read_text(encoding="utf-8")
    simulation = (root / "transport_simulation.cpp").read_text(encoding="utf-8")
    methods = "\n".join([
        _method(transport, "UsbStringDescriptorIndices Esp32UsbTransport::get_string_descriptor_indices() const {"),
        _method(transport, "void Esp32UsbTransport::handle_new_device(uint8_t dev_addr) {"),
        _method(transport, "void Esp32UsbTransport::handle_device_gone(usb_device_handle_t dev_hdl) {"),
        _method(simulation, "UsbStringDescriptorIndices SimulatedTransport::get_string_descriptor_indices() const {"),
    ])
    harness = r"""
#include <atomic>
#include <cassert>
#include <cstdint>
#include <mutex>

#define ESP_LOGD(...) ((void) 0)
#define ESP_LOGI(...) ((void) 0)
#define ESP_LOGW(...) ((void) 0)
#define ESP_LOGE(...) ((void) 0)
using esp_err_t = int;
using usb_device_handle_t = void *;
constexpr int ESP_OK = 0, ESP_FAIL = 1, USB_CLASS_HID = 3;
struct UsbStringDescriptorIndices { uint8_t manufacturer{0}, product{0}, serial{0}; };
struct usb_device_info_t { int speed; };
struct usb_device_desc_t {
  uint16_t idVendor, idProduct;
  uint8_t iManufacturer, iProduct, iSerialNumber, bDeviceClass;
};
usb_device_desc_t descriptor;
int claim_result = ESP_OK;
esp_err_t usb_host_device_open(void *, uint8_t, void **handle) {
  *handle = reinterpret_cast<void *>(1);
  return ESP_OK;
}
esp_err_t usb_host_device_info(void *, usb_device_info_t *info) { info->speed = 1; return ESP_OK; }
esp_err_t usb_host_get_device_descriptor(void *, const usb_device_desc_t **out) {
  *out = &descriptor;
  return ESP_OK;
}
void usb_host_device_close(void *, void *) {}
void usb_host_interface_release(void *, void *, uint8_t) {}

struct Esp32UsbTransport {
  struct Device {
    void *client_hdl{nullptr}, *dev_hdl{nullptr};
    uint8_t address{0}, interface_num{0};
    uint16_t vendor_id{0}, product_id{0};
    int speed{0};
    UsbStringDescriptorIndices string_indices{};
  } device_;
  mutable std::mutex device_mutex_;
  std::atomic<bool> connected_{false}, initialized_{true};
  bool is_connected() const { return connected_ && initialized_; }
  esp_err_t claim_interface() { return claim_result; }
  esp_err_t find_endpoints() { return ESP_OK; }
  UsbStringDescriptorIndices get_string_descriptor_indices() const;
  void handle_new_device(uint8_t);
  void handle_device_gone(usb_device_handle_t);
};
struct SimulatedTransport {
  bool connected{false};
  bool is_connected() const { return connected; }
  UsbStringDescriptorIndices get_string_descriptor_indices() const;
};

METHODS

int main() {
  Esp32UsbTransport transport;
  descriptor = {0x051d, 2, 1, 2, 3, 0};
  transport.handle_new_device(1);
  auto indices = transport.get_string_descriptor_indices();
  assert(indices.manufacturer == 1 && indices.product == 2 && indices.serial == 3);
  transport.handle_device_gone(reinterpret_cast<void *>(1));
  indices = transport.get_string_descriptor_indices();
  assert(indices.manufacturer == 0 && indices.product == 0 && indices.serial == 0);

  descriptor = {0x0764, 4, 3, 1, 2, 0};
  transport.handle_new_device(2);
  indices = transport.get_string_descriptor_indices();
  assert(indices.manufacturer == 3 && indices.product == 1 && indices.serial == 2);
  transport.handle_device_gone(reinterpret_cast<void *>(1));

  claim_result = ESP_FAIL;
  transport.handle_new_device(3);
  indices = transport.get_string_descriptor_indices();
  assert(indices.manufacturer == 0 && indices.product == 0 && indices.serial == 0);
  assert(transport.device_.string_indices.manufacturer == 0);

  SimulatedTransport simulated;
  assert(simulated.get_string_descriptor_indices().manufacturer == 0);
  simulated.connected = true;
  indices = simulated.get_string_descriptor_indices();
  assert(indices.manufacturer == 1 && indices.product == 2 && indices.serial == 3);
}
"""
    _compile_and_run(workspace_root, tmp_path, harness.replace("METHODS", methods))


def test_usb_control_transfer_lifetime_and_recovery(workspace_root, tmp_path):
    source = (workspace_root / "components" / "ups_hid" / "transport_esp32.cpp").read_text(
        encoding="utf-8"
    )
    context = ("struct UsbControlTransferContext {" +
               source.split("struct UsbControlTransferContext {", 1)[1].split("\n};", 1)[0] +
               "\n};")
    methods = "\n".join(
        _method(source, signature)
        for signature in (
            "bool Esp32UsbTransport::is_connected() const {",
            "esp_err_t Esp32UsbTransport::hid_get_report(",
            "esp_err_t Esp32UsbTransport::hid_set_report(",
            "esp_err_t Esp32UsbTransport::get_string_descriptor(",
            "esp_err_t Esp32UsbTransport::submit_control_transfer(",
        )
    )
    harness = r"""
#include <algorithm>
#include <atomic>
#include <cassert>
#include <cctype>
#include <cstdint>
#include <cstring>
#include <memory>
#include <mutex>
#include <new>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#define ESP_LOGD(...) ((void) 0)
#define ESP_LOGI(...) ((void) 0)
#define ESP_LOGW(...) ((void) 0)
#define ESP_LOGE(...) ((void) 0)
#define pdMS_TO_TICKS(ms) (ms)
using esp_err_t = int;
constexpr int ESP_OK = 0, ESP_FAIL = 1, ESP_ERR_INVALID_ARG = 2,
              ESP_ERR_INVALID_STATE = 3, ESP_ERR_NO_MEM = 4,
              ESP_ERR_TIMEOUT = 5, ESP_ERR_INVALID_SIZE = 6,
              ESP_ERR_INVALID_RESPONSE = 7;
constexpr int pdTRUE = 1, pdFALSE = 0, USB_TRANSFER_STATUS_COMPLETED = 0;
constexpr uint8_t USB_BM_REQUEST_TYPE_DIR_IN = 0x80,
                  USB_BM_REQUEST_TYPE_DIR_OUT = 0,
                  USB_BM_REQUEST_TYPE_TYPE_CLASS = 0x20,
                  USB_BM_REQUEST_TYPE_TYPE_STANDARD = 0,
                  USB_BM_REQUEST_TYPE_RECIP_INTERFACE = 1,
                  USB_BM_REQUEST_TYPE_RECIP_DEVICE = 0,
                  USB_B_REQUEST_GET_DESCRIPTOR = 6,
                  USB_B_DESCRIPTOR_TYPE_STRING = 3;
namespace timing {
constexpr uint32_t USB_CONTROL_TRANSFER_TIMEOUT_MS = 100;
constexpr uint32_t USB_SEMAPHORE_TIMEOUT_MS = 100;
}
const char *esp_err_to_name(esp_err_t) { return "error"; }

struct FakeSemaphore {
  std::mutex mutex;
  bool given{false};
};
using SemaphoreHandle_t = FakeSemaphore *;
#pragma pack(push, 1)
struct usb_setup_packet_t {
  uint8_t bmRequestType, bRequest;
  uint16_t wValue, wIndex, wLength;
};
#pragma pack(pop)
static_assert(sizeof(usb_setup_packet_t) == 8);
struct usb_transfer_t {
  uint8_t *data_buffer;
  size_t data_buffer_size;
  void *device_handle;
  uint8_t bEndpointAddress;
  size_t num_bytes;
  uint32_t timeout_ms;
  void *context;
  void (*callback)(usb_transfer_t *);
  int status, actual_num_bytes;
  std::atomic<bool> in_flight{false};
};

std::atomic<int> transfers_allocated{0}, transfers_freed{0};
std::atomic<int> semaphores_created{0}, semaphores_deleted{0};
std::atomic<usb_transfer_t *> pending_transfer{nullptr};
int submissions = 0, next_status = USB_TRANSFER_STATUS_COMPLETED;
bool fail_semaphore = false, fail_submit = false, complete_on_submit = true;
bool force_timeout = false, complete_at_timeout = false, invalid_length = false;
std::vector<uint8_t> next_response, last_payload;
usb_setup_packet_t last_setup{};
std::mutex *probe_device_mutex = nullptr;

void probe_lock(bool should_be_locked) {
  if (!probe_device_mutex) return;
  bool locked = false;
  std::thread probe([&] {
    locked = !probe_device_mutex->try_lock();
    if (!locked) probe_device_mutex->unlock();
  });
  probe.join();
  assert(locked == should_be_locked);
}

esp_err_t usb_host_transfer_alloc(size_t size, int, usb_transfer_t **out) {
  auto *transfer = new usb_transfer_t{};
  transfer->data_buffer = new uint8_t[size]{};
  transfer->data_buffer_size = size;
  *out = transfer;
  ++transfers_allocated;
  return ESP_OK;
}
esp_err_t usb_host_transfer_free(usb_transfer_t *transfer) {
  assert(!transfer->in_flight.load());
  delete[] transfer->data_buffer;
  delete transfer;
  ++transfers_freed;
  return ESP_OK;
}
SemaphoreHandle_t xSemaphoreCreateBinary() {
  if (fail_semaphore) return nullptr;
  ++semaphores_created;
  return new FakeSemaphore;
}
void vSemaphoreDelete(SemaphoreHandle_t semaphore) {
  delete semaphore;
  ++semaphores_deleted;
}
void xSemaphoreGive(SemaphoreHandle_t semaphore) {
  std::lock_guard<std::mutex> lock(semaphore->mutex);
  semaphore->given = true;
}
void complete_transfer(usb_transfer_t *transfer) {
  assert(transfer && transfer->in_flight.exchange(false));
  transfer->status = next_status;
  transfer->actual_num_bytes = static_cast<int>(sizeof(usb_setup_packet_t));
  if ((last_setup.bmRequestType & USB_BM_REQUEST_TYPE_DIR_IN) != 0) {
    size_t count = std::min(next_response.size(), transfer->data_buffer_size - sizeof(usb_setup_packet_t));
    memcpy(transfer->data_buffer + sizeof(usb_setup_packet_t), next_response.data(), count);
    transfer->actual_num_bytes += static_cast<int>(count);
  } else {
    transfer->actual_num_bytes = static_cast<int>(transfer->num_bytes);
  }
  if (invalid_length) transfer->actual_num_bytes = static_cast<int>(transfer->data_buffer_size + 1);
  transfer->callback(transfer);
}
void complete_pending() {
  auto *transfer = pending_transfer.exchange(nullptr);
  complete_transfer(transfer);
}
int xSemaphoreTake(SemaphoreHandle_t semaphore, uint32_t) {
  probe_lock(false);
  if (complete_at_timeout) {
    complete_pending();
    return pdFALSE;
  }
  if (force_timeout) return pdFALSE;
  std::lock_guard<std::mutex> lock(semaphore->mutex);
  return semaphore->given ? pdTRUE : pdFALSE;
}
esp_err_t usb_host_transfer_submit_control(void *, usb_transfer_t *transfer) {
  probe_lock(true);
  ++submissions;
  last_setup = *reinterpret_cast<usb_setup_packet_t *>(transfer->data_buffer);
  last_payload.assign(transfer->data_buffer + sizeof(usb_setup_packet_t),
                      transfer->data_buffer + transfer->num_bytes);
  if (fail_submit) return ESP_FAIL;
  assert(!pending_transfer.load());
  transfer->in_flight.store(true);
  pending_transfer.store(transfer);
  if (complete_on_submit) complete_pending();
  return ESP_OK;
}

enum class UsbControlTransferState : uint8_t { IDLE, IN_FLIGHT, TIMED_OUT };

CONTEXT

struct Esp32UsbTransport {
  struct Device {
    void *dev_hdl{reinterpret_cast<void *>(1)};
    void *client_hdl{reinterpret_cast<void *>(2)};
    uint8_t interface_num{4};
  } device_;
  std::mutex device_mutex_, control_transfer_mutex_;
  std::atomic<bool> connected_{true}, initialized_{true};
  std::shared_ptr<std::atomic<UsbControlTransferState>> control_transfer_state_{
      std::make_shared<std::atomic<UsbControlTransferState>>(UsbControlTransferState::IDLE)};
  std::string error;
  void set_last_error(const std::string &message) { error = message; }
  bool is_connected() const;
  esp_err_t hid_get_report(uint8_t, uint8_t, uint8_t *, size_t *, uint32_t);
  esp_err_t hid_set_report(uint8_t, uint8_t, const uint8_t *, size_t, uint32_t);
  esp_err_t get_string_descriptor(uint8_t, std::string &);
  esp_err_t submit_control_transfer(usb_transfer_t *, uint32_t, uint8_t *, size_t *,
                                    std::unique_lock<std::mutex> &);
};

METHODS

void assert_balanced() {
  assert(!pending_transfer.load());
  assert(transfers_allocated.load() == transfers_freed.load());
  assert(semaphores_created.load() == semaphores_deleted.load());
}

int main() {
  Esp32UsbTransport transport;
  uint8_t buffer[80]{};
  size_t length = sizeof(buffer);
  next_response = {0xa1, 0xb2, 0xc3};
  probe_device_mutex = &transport.device_mutex_;
  assert(transport.hid_get_report(3, 7, buffer, &length, 10) == ESP_OK);
  probe_device_mutex = nullptr;
  assert(length == 3 && buffer[0] == 0xa1 && buffer[2] == 0xc3);
  assert(last_setup.bRequest == 1 && last_setup.wValue == 0x0307);
  assert(last_setup.wIndex == 4 && last_setup.wLength == 64);
  assert_balanced();

  const uint8_t payload[] = {7, 42};
  assert(transport.hid_set_report(3, 8, payload, sizeof(payload), 10) == ESP_OK);
  assert(last_setup.bRequest == 9 && last_setup.wValue == 0x0308);
  assert(last_payload == std::vector<uint8_t>({7, 42}));
  assert_balanced();

  std::string result;
  next_response = {8, 3, 'A', 0, 'B', 0, ' ', 0};
  assert(transport.get_string_descriptor(2, result) == ESP_OK && result == "AB");
  assert(last_setup.bRequest == USB_B_REQUEST_GET_DESCRIPTOR && last_setup.wValue == 0x0302);
  next_response = {2, 4};
  assert(transport.get_string_descriptor(2, result) == ESP_ERR_INVALID_RESPONSE && result.empty());
  next_response = {1};
  assert(transport.get_string_descriptor(2, result) == ESP_ERR_INVALID_SIZE);
  assert_balanced();

  fail_submit = true;
  length = sizeof(buffer);
  assert(transport.hid_get_report(3, 7, buffer, &length, 10) == ESP_FAIL && length == 0);
  fail_submit = false;
  fail_semaphore = true;
  assert(transport.hid_set_report(3, 8, payload, sizeof(payload), 10) == ESP_ERR_NO_MEM);
  fail_semaphore = false;
  next_status = 1;
  length = sizeof(buffer);
  assert(transport.hid_get_report(3, 7, buffer, &length, 10) == ESP_FAIL && length == 0);
  next_status = USB_TRANSFER_STATUS_COMPLETED;
  invalid_length = true;
  length = sizeof(buffer);
  assert(transport.hid_get_report(3, 7, buffer, &length, 10) == ESP_ERR_INVALID_SIZE && length == 0);
  invalid_length = false;
  assert_balanced();

  complete_on_submit = false;
  force_timeout = true;
  length = sizeof(buffer);
  assert(transport.hid_get_report(3, 7, buffer, &length, 10) == ESP_ERR_TIMEOUT && length == 0);
  assert(!transport.is_connected());
  assert(transport.control_transfer_state_->load() == UsbControlTransferState::TIMED_OUT);
  assert(transfers_allocated.load() - transfers_freed.load() == 1);
  int previous_submissions = submissions;
  assert(transport.hid_set_report(3, 8, payload, sizeof(payload), 10) == ESP_ERR_INVALID_STATE);
  assert(submissions == previous_submissions);
  assert(transfers_allocated.load() - transfers_freed.load() == 1);
  complete_pending();
  assert(transport.is_connected());
  assert(transport.control_transfer_state_->load() == UsbControlTransferState::IDLE);
  assert_balanced();

  assert(transport.hid_set_report(3, 8, payload, sizeof(payload), 10) == ESP_ERR_TIMEOUT);
  complete_pending();
  result = "stale";
  assert(transport.get_string_descriptor(2, result) == ESP_ERR_TIMEOUT && result.empty());
  complete_pending();
  assert_balanced();

  force_timeout = false;
  complete_at_timeout = true;
  length = sizeof(buffer);
  assert(transport.hid_get_report(3, 7, buffer, &length, 10) == ESP_ERR_TIMEOUT);
  assert(transport.is_connected());
  assert(transport.control_transfer_state_->load() == UsbControlTransferState::IDLE);
  complete_at_timeout = false;
  complete_on_submit = true;
  next_response = {42};
  length = sizeof(buffer);
  assert(transport.hid_get_report(3, 7, buffer, &length, 10) == ESP_OK && buffer[0] == 42);
  assert_balanced();

  complete_on_submit = false;
  force_timeout = true;
  for (int i = 0; i < 128; ++i) {
    std::thread callback([] {
      usb_transfer_t *transfer = nullptr;
      while (!(transfer = pending_transfer.exchange(nullptr))) std::this_thread::yield();
      complete_transfer(transfer);
    });
    length = sizeof(buffer);
    assert(transport.hid_get_report(3, 7, buffer, &length, 10) == ESP_ERR_TIMEOUT);
    callback.join();
    assert(transport.is_connected());
    assert(transport.control_transfer_state_->load() == UsbControlTransferState::IDLE);
    assert_balanced();
  }

  std::weak_ptr<std::atomic<UsbControlTransferState>> pending_lifetime;
  {
    auto temporary = std::make_unique<Esp32UsbTransport>();
    pending_lifetime = temporary->control_transfer_state_;
    length = sizeof(buffer);
    assert(temporary->hid_get_report(3, 7, buffer, &length, 10) == ESP_ERR_TIMEOUT);
  }
  assert(!pending_lifetime.expired());
  complete_pending();
  assert(pending_lifetime.expired());
  assert_balanced();
}
"""
    _compile_and_run(workspace_root, tmp_path, harness.replace("CONTEXT", context).replace("METHODS", methods))


def test_disconnect_during_poll_does_not_exhaust_retries(workspace_root, tmp_path):
    source = (workspace_root / "components" / "ups_hid" / "ups_hid.cpp").read_text(
        encoding="utf-8"
    )
    method = _method(source, "void UpsHidComponent::update() {")
    harness = r"""
#include <cassert>
#include <cstdint>
#include <memory>

#define ESP_LOGD(...) ((void) 0)
#define ESP_LOGI(...) ((void) 0)
#define ESP_LOGW(...) ((void) 0)
#define ESP_LOGE(...) ((void) 0)

uint32_t millis() { return 123; }
struct Transport {
  bool connected{true};
  bool is_connected() const { return connected; }
};
struct UpsHidComponent {
  Transport *transport_;
  std::unique_ptr<int> active_protocol_;
  uint32_t consecutive_failures_{0}, max_consecutive_failures_{5}, last_successful_read_{0};
  bool detect_success{false}, read_success{false}, disconnect_during_detection{false};
  bool disconnect_during_read{false}, failed{false};
  int sensor_updates{0}, timer_updates{0};
  bool detect_protocol() {
    if (disconnect_during_detection) transport_->connected = false;
    if (detect_success) active_protocol_ = std::make_unique<int>(1);
    return detect_success;
  }
  bool read_ups_data() {
    if (disconnect_during_read) transport_->connected = false;
    return read_success;
  }
  void update_sensors() { ++sensor_updates; }
  void check_and_update_timers() { ++timer_updates; }
  void mark_failed() { failed = true; }
  void update();
};

METHOD

int main() {
  Transport transport;
  UpsHidComponent component{&transport};
  component.consecutive_failures_ = 5;
  component.disconnect_during_detection = true;
  component.update();
  assert(!component.failed && component.consecutive_failures_ == 5);

  transport.connected = true;
  component.disconnect_during_detection = false;
  component.detect_success = true;
  component.read_success = true;
  component.update();
  assert(component.active_protocol_ && component.consecutive_failures_ == 0);
  assert(component.sensor_updates == 1 && component.timer_updates == 1);
  assert(component.last_successful_read_ == 123);

  component.last_successful_read_ = 100;
  component.disconnect_during_read = true;
  component.update();
  assert(component.active_protocol_ && component.consecutive_failures_ == 0);
  assert(component.sensor_updates == 1 && component.timer_updates == 1);
  assert(component.last_successful_read_ == 100);

  transport.connected = true;
  component.consecutive_failures_ = 5;
  component.read_success = false;
  component.update();
  assert(component.active_protocol_ && component.consecutive_failures_ == 5);

  transport.connected = true;
  component.disconnect_during_read = false;
  component.update();
  assert(!component.active_protocol_ && component.consecutive_failures_ == 0);

  component.detect_success = false;
  component.consecutive_failures_ = 5;
  component.update();
  assert(component.failed);
}
"""
    _compile_and_run(workspace_root, tmp_path, harness.replace("METHOD", method))


def test_disconnected_poll_preserves_previous_data(workspace_root, tmp_path):
    source = (workspace_root / "components" / "ups_hid" / "ups_hid.cpp").read_text(
        encoding="utf-8"
    )
    method = _method(source, "bool UpsHidComponent::read_ups_data() {")
    harness = r"""
#include <cassert>
#include <cstdint>
#include <memory>
#include <mutex>
#include <utility>
#include "data_composite.h"

#define ESP_LOGV(...) ((void) 0)
#define ESP_LOGW(...) ((void) 0)
using namespace esphome::ups_hid;
struct Transport {
  bool connected{true};
  bool is_connected() const { return connected; }
};
struct Protocol {
  Transport *transport_;
  bool disconnect{false};
  bool read_data(UpsData &data) {
    data.battery.level = 25;
    data.device.model = "new model";
    if (disconnect) transport_->connected = false;
    return true;
  }
};
struct UpsHidComponent {
  Transport *transport_;
  std::unique_ptr<Protocol> active_protocol_;
  std::mutex data_mutex_;
  UpsData ups_data_;
  bool read_ups_data();
};

METHOD

int main() {
  Transport transport;
  UpsHidComponent component{&transport};
  component.active_protocol_ = std::make_unique<Protocol>(Protocol{&transport, true});
  component.ups_data_.battery.level = 90;
  component.ups_data_.power.input_voltage = 120;
  component.ups_data_.device.model = "previous model";
  component.ups_data_.device.detected_protocol = DeviceInfo::PROTOCOL_CYBERPOWER_HID;

  assert(!component.read_ups_data());
  assert(component.ups_data_.battery.level == 90 && component.ups_data_.power.input_voltage == 120);
  assert(component.ups_data_.device.model == "previous model");

  transport.connected = true;
  component.active_protocol_->disconnect = false;
  assert(component.read_ups_data());
  assert(component.ups_data_.battery.level == 25 && std::isnan(component.ups_data_.power.input_voltage));
  assert(component.ups_data_.device.model == "new model");
  assert(component.ups_data_.device.detected_protocol == DeviceInfo::PROTOCOL_CYBERPOWER_HID);
}
"""
    _compile_and_run(workspace_root, tmp_path, harness.replace("METHOD", method))

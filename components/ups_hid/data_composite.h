#pragma once

#include "data_battery.h"
#include "data_power.h"
#include "data_device.h"
#include "data_test.h"
#include "data_config.h"
#include "constants_ups.h"
#include <cstdint>
#include <cstring>  // For memcmp

namespace esphome {
namespace ups_hid {

/**
 * Clean UPS Composite Data Structure
 * 
 * Contains all UPS data organized into logical components following
 * Single Responsibility Principle. No legacy compatibility code.
 */
struct UpsCompositeData {
  // Specialized data components
  BatteryData battery;
  PowerData power;
  DeviceInfo device;
  TestStatus test;
  ConfigData config;
  
  // Validation and utility methods
  bool is_valid() const {
    return battery.is_valid() || power.is_valid() || device.is_valid() || 
           test.is_valid() || config.is_valid();
  }
  
  bool has_core_data() const {
    return battery.is_valid() && power.is_valid();
  }

  bool is_online() const {
    return power.input_voltage_valid();
  }

  bool is_charging() const {
    const auto &battery_status_text = battery.status;
    if (battery_status_text.rfind(battery_status::CHARGING, 0) == 0) return true;
    if (battery_status_text.rfind(battery_status::DISCHARGING, 0) == 0 ||
        battery_status_text.rfind(battery_status::NOT_CHARGING, 0) == 0 ||
        battery_status_text.rfind(battery_status::FULLY_CHARGED, 0) == 0 ||
        battery_status_text.rfind(battery_status::NORMAL, 0) == 0 ||
        battery_status_text.rfind(battery_status::NOT_PRESENT, 0) == 0) return false;
    return power.input_voltage_valid() && !std::isnan(battery.level) && battery.level < 100.0f;
  }

  bool has_fault() const {
    return power.fault || power.is_input_out_of_range() || (!power.is_valid() && !battery.is_valid());
  }
  
  // Clean reset without legacy flags
  void reset() {
    battery.reset();
    power.reset();
    device.reset();
    test.reset();
    config.reset();
  }
  
  // Copy constructor and assignment for safe copying
  UpsCompositeData() = default;
  UpsCompositeData(const UpsCompositeData&) = default;
  UpsCompositeData& operator=(const UpsCompositeData&) = default;
  UpsCompositeData(UpsCompositeData&&) = default;
  UpsCompositeData& operator=(UpsCompositeData&&) = default;
};

// Type alias for cleaner naming
using UpsData = UpsCompositeData;

}  // namespace ups_hid
}  // namespace esphome
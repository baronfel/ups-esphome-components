#pragma once

#include "esphome/core/defines.h"
#ifdef USE_NUMBER

#include "esphome/core/component.h"
#include "esphome/components/number/number.h"
#include "ups_hid.h"

namespace esphome {
namespace ups_hid {

enum DelayType {
  DELAY_SHUTDOWN,
  DELAY_START,
  DELAY_REBOOT,
};

class UpsDelayNumber : public number::Number, public Component {
 public:
  void setup() override;
  void dump_config() override;
  
  void set_parent(UpsHidComponent *parent) { this->parent_ = parent; }
  void set_delay_type(DelayType type) { this->delay_type_ = type; }
  DelayType get_delay_type() const { return this->delay_type_; }
  
  // Called when user changes the number value
  void control(float value) override;
  
  // Update the displayed value from UPS data
  void update_value(float value);
  
 protected:
  UpsHidComponent *parent_{nullptr};
  DelayType delay_type_{DELAY_SHUTDOWN};
  bool has_published_value_{false};
  
  const char *delay_type_to_string() const;
};

}  // namespace ups_hid
}  // namespace esphome

#endif
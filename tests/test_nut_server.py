"""Host-side regression tests for NUT client timeout cleanup."""

import shutil
import subprocess

import pytest


def test_client_timeout_cleanup(workspace_root, tmp_path):
    compiler = shutil.which("g++") or shutil.which("clang++")
    if compiler is None:
        pytest.skip("A host C++ compiler is required")

    source = (workspace_root / "components" / "nut_server" / "nut_server.cpp").read_text()
    cleanup = source.split("void NutServerComponent::cleanup_inactive_clients() {", 1)[1]
    cleanup = cleanup.split("\n}\n", 1)[0]
    # Advance activity during lock acquisition to reproduce the interleaving deterministically.
    cleanup = cleanup.replace("std::lock_guard<std::mutex>", "std::lock_guard<ActivityMutex>")
    header = (workspace_root / "components" / "nut_server" / "nut_server.h").read_text()
    timeout = header.split("static constexpr uint32_t CLIENT_TIMEOUT_MS = ", 1)[1].split(";", 1)[0]
    harness = r"""
#include <cassert>
#include <cstdint>
#include <mutex>
#include <vector>

#define ESP_LOGD(...) ((void) 0)
constexpr uint32_t CLIENT_TIMEOUT_MS = TIMEOUT_VALUE;
uint32_t clock_ms;
uint32_t millis() { return clock_ms; }

struct Client {
  bool active;
  uint32_t last_activity;
  bool is_active() const { return active; }
};

struct ActivityMutex {
  Client *activity_on_lock{nullptr};
  void lock() {
    if (activity_on_lock != nullptr) {
      clock_ms += 10;
      activity_on_lock->last_activity = clock_ms;
      activity_on_lock->active = true;
    }
  }
  void unlock() {}
};

struct NutServerComponent {
  std::vector<Client> clients_;
  ActivityMutex clients_mutex_;
  void disconnect_client(Client &client) { client.active = false; }
  void cleanup_inactive_clients() { CLEANUP_BODY
  }
};

int main() {
  // Both a received command and a newly accepted connection can update activity.
  for (bool initially_active : {false, true}) {
    clock_ms = 100;
    NutServerComponent server{{{initially_active, 100}}, {}};
    server.clients_mutex_.activity_on_lock = &server.clients_[0];
    server.cleanup_inactive_clients();
    assert(server.clients_[0].active);
  }

  struct Case { uint32_t now; uint32_t last; bool active; bool expected; };
  for (const auto &test : {
      Case{60001, 0, true, true},
      Case{CLIENT_TIMEOUT_MS, 0, true, true},
      Case{CLIENT_TIMEOUT_MS + 1, 0, true, false},
      Case{20, UINT32_MAX - 10, true, true},
      Case{CLIENT_TIMEOUT_MS, UINT32_MAX - 10, true, false},
      Case{100, 0, false, false},
  }) {
    clock_ms = test.now;
    NutServerComponent server{{{test.active, test.last}}, {}};
    server.cleanup_inactive_clients();
    assert(server.clients_[0].active == test.expected);
  }
}
"""
    harness = harness.replace("TIMEOUT_VALUE", timeout).replace("CLEANUP_BODY", cleanup)
    cpp = tmp_path / "timeout.cpp"
    executable = tmp_path / "timeout.exe"
    cpp.write_text(harness)
    subprocess.run(
        [compiler, "-std=c++17", str(cpp), "-o", str(executable)],
        check=True, capture_output=True, text=True, timeout=60,
    )
    subprocess.run([str(executable)], check=True, capture_output=True, text=True, timeout=10)

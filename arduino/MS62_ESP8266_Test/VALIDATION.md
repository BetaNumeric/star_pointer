# Validation

Checked on 2026-11-20:

- Compared GPIO14/D5 mapping against the ESP8266 Arduino core 3.1.2 D1 R1
  and D1 mini/R2 variant headers. Both map D5 to GPIO14.
- Checked the ESP8266 Servo API: its four-argument attach accepts pin, min/max
  pulse limits, and an explicit starting pulse. The sketch uses that overload.
- Compiled the actual sketch source as host C++11, with test-only Arduino,
  Wi-Fi, and Servo shims. Built with `-Wall -Wextra -Werror`.
- Ran assertions for output-disabled startup; Wi-Fi off; known first pulse;
  initial and expanded limits; gradual movement; invalid/non-finite/malformed
  numbers; stop; disabling without newline; RAM marks, replacement, capacity,
  CSV formatting/sorting; oversized input; and millis() rollover.
- All host tests passed.

v1.1 regression checks additionally cover expanding an active 500–2100 µs
window, reaching 2150 µs after expansion, capped repeated expansion, rejection
of extra arguments, and expansion causing no movement or output enablement.

No physical servo/D1 was available. These checks do not verify electrical
signal acceptance, power delivery, hardware timing, shaft angles or jitter.
An actual ESP8266 toolchain compile was attempted but board-package downloads
were unavailable to Arduino CLI in this environment. Host compilation is not
an ESP8266 binary build; use Arduino IDE Verify/Upload before testing.

To run the host tests with g++ from this folder:

```sh
g++ -std=c++11 -DESP8266 -Wall -Wextra -Werror -Itests tests/test.cpp -o tests/test
./tests/test
```

Test shims live only in `tests/`. Arduino IDE uses the real core headers and
bundled Servo/Wi-Fi libraries, not these test shims.

# Auto speed: bounded five-unit wheel steps

The difference is measured in the instrument display unit (km/h or mph). At an
absolute difference of at least five, send one +5 or -5 0x3C2 mux-1 frame;
differences of one to four use +1 or -1. For example, 82 to 90 proceeds
82 → 87 → 88 → 89 → 90, without aligning to a multiple of five.

Wait for instrument feedback after each step, then recompute the difference.
Opposite-direction feedback yields to the driver. Feedback timeouts pause and
retry only a bounded number of times. The existing master switch, brake/cancel,
manual override, template freshness, timing and Panda runtime-rule checks remain.
No new offroad/unengaged CAN permission is introduced.

Run the controller regression with the paired host on PYTHONPATH:
`python3 -m unittest discover -s plugins/auto_speed/tests -p test_step_sizes.py`.
The paired host rule reference must admit signed-six-bit values 1, 5, 59 and 63;
59 encodes -5. No firmware ABI upgrade is required.

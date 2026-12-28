import json
import unittest

import catcher_watch as watch
import catchers

HELP = """Usage: shop [OPTIONS]
  -c, --command=COMMAND    run one command
  -t, --tuples-only        print rows only
  -d, --data <data>        what is sent
      --password[=name]    ask for it, or take it
  -#, --debug[=#]          write what happens
      --serve [TOKEN]      answer others
  \x1b[32m--colour\x1b[00m                 in colour
  --                       the rest are no options
------------------------- -----------
not -an option
"""
WORDS = """OPTIONS include:
   -[no]header          turn headers on or off
   -newline SEP         what stands between rows
   -lookaside SIZE N    use N entries
   -cmd COMMAND         run it
"""


class Watch(unittest.TestCase):
    def test_a_help_text_is_read_for_its_options_and_what_they_take(self):
        self.assertEqual(watch.listed(HELP, False), {
            "-c": 1, "--command": 1, "-t": 0, "--tuples-only": 0, "-d": 1, "--data": 1, "--password": 0,
            "-#": 0, "--debug": 0, "--serve": None, "--colour": 0,
        })
        self.assertEqual(watch.listed(WORDS, True), {
            "-header": 0, "-noheader": 0, "-newline": 1, "-lookaside": 2, "-cmd": 1,
        })

    def test_what_a_catcher_does_not_have_or_has_otherwise_differs(self):
        catcher = {"takes": ["-c", "-t"], "flags": ["--gone"], "skips": ["--serve"]}
        self.assertEqual(watch.compare(catcher, {"-c": 1, "-t": 0, "-n": 1, "-o": None, "--serve": None}), [
            "`-n` is new: it belongs in `takes`",
            "`-o` is new: it belongs in `skips`",
            "`-t` takes 0 values now and not 1",
        ])

    def test_what_a_runner_printed_is_read_as_pigit_reads_it(self):
        go = watch.every()["go-tests"]
        said = "--- FAIL: TestTotals (0.00s)\n    --- FAIL: TestTotals/with_tax (0.00s)\nFAIL\nFAIL\tshop/cart\t0.002s\nok  \tshop/till\t0.002s\nFAIL\n"
        self.assertEqual(watch.read(go, said), {
            "passed": 0, "failed": 1, "skipped": 0, "names": ["TestTotals"], "groups": [1, 1]})
        ruby = watch.every()["minitest"]
        said = "CartTest#test_totals [a.rb:4]:\nExpected: 2\n4 runs, 2 assertions, 1 failures, 1 errors, 1 skips\n"
        self.assertEqual(watch.read(ruby, said), {
            "passed": 1, "failed": 2, "skipped": 1, "names": ["CartTest#test_totals"], "groups": [0, 0]})

    def test_each_runner_that_is_described_has_a_sample_and_each_sample_a_runner(self):
        described = {one["id"] for one in catchers.own() if one.get("results")}
        samples = {path.parent.name for path in watch.SAMPLES.glob("*/sample.json")}
        self.assertEqual(described, samples)
        for name in samples:
            sample = json.loads((watch.SAMPLES / name / "sample.json").read_text())
            self.assertTrue(sample["image"] and sample["runs"], name)


if __name__ == "__main__":
    unittest.main()

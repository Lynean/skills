#!/usr/bin/env python3
"""Unit tests for C/C++ raw pointers, pointer aliases, references, smart pointers, and non-static globals."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import analyzer  # noqa: E402

CPP_SRC = r"""
#include <memory>

typedef struct {
    int count;
    double avg;
} Stats;

Stats *g_ctx = nullptr;
int shared_ticks = 0;

// @desc Reset stats through raw pointer
void reset_stats(Stats *s) {
    s->count = 0;
    s->avg = 0.0;
    shared_ticks = 0;
}

// @desc Accumulate sample through C++ reference
void add_sample(Stats& s, double val) {
    s.count += 1;
    s.avg = val;
    shared_ticks += 1;
}

// @desc Read stats by value after pointer mutation
double read_avg(Stats s) {
    return s.avg;
}

// @desc Mutate integer counter via raw pointer dereference
void bump_counter(int *counter) {
    *counter += 1;
}

// @desc Read integer counter via const pointer
int get_counter(const int *counter) {
    return *counter;
}

// @desc Update shared_ptr state
void touch_shared(std::shared_ptr<Stats> sp) {
    sp->count += 1;
}

// @desc Read shared_ptr state
int read_shared(const std::shared_ptr<Stats>& sp) {
    return sp->count;
}

// @desc Main pipeline exercising C/C++ pointers, pointer aliases, refs, and smart pointers
// @entry
int main() {
    Stats st;
    Stats *p = &st;
    int clicks = 0;
    std::shared_ptr<Stats> sp = std::make_shared<Stats>();

    reset_stats(p);
    add_sample(st, 42.5);
    double a = read_avg(st);

    int *cp = &clicks;
    bump_counter(cp);
    int c = get_counter(&clicks);

    touch_shared(sp);
    int sc = read_shared(sp);
    return (int)a + c + sc;
}
"""


class CppPointerSharedStateTests(unittest.TestCase):
    def test_pointers_aliases_refs_smart_ptrs_and_globals(self):
        res = analyzer.analyze_project([{"name": "demo.cpp", "path": "demo.cpp", "content": CPP_SRC}], "c")
        self.assertEqual(res["preset"], "embedded")
        g = res["graphs"]["main"]
        store_vars = {s["var"] for s in g["stores"]}
        for expected in ("st", "clicks", "sp", "shared_ticks"):
            self.assertIn(expected, store_vars, f"Missing shared state: {expected}")


if __name__ == "__main__":
    unittest.main()

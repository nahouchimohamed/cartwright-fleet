import pytest

from cartwright.metrics import Counter, Gauge, MetricsError, Registry, sync_counter


def test_a_counter_without_labels_starts_at_zero():
    registry = Registry()
    registry.counter("jobs_total", "Jobs run.")
    assert (
        registry.render()
        == "# HELP jobs_total Jobs run.\n# TYPE jobs_total counter\njobs_total 0\n"
    )


def test_counters_add_up_per_label_set():
    registry = Registry()
    jobs = registry.counter("jobs_total", "Jobs run.", ["state"])
    jobs.inc(state="done")
    jobs.inc(2, state="done")
    jobs.inc(state="failed")
    assert jobs.value(state="done") == 3 and jobs.value(state="failed") == 1
    lines = registry.render().splitlines()
    assert 'jobs_total{state="done"} 3' in lines and 'jobs_total{state="failed"} 1' in lines


def test_a_counter_cannot_go_down():
    with pytest.raises(MetricsError, match="cannot go down"):
        Counter("c_total", "c").inc(-1)


def test_labels_must_match_the_declaration():
    jobs = Counter("jobs_total", "Jobs.", ["state"])
    with pytest.raises(MetricsError, match="takes labels"):
        jobs.inc()
    with pytest.raises(MetricsError, match="takes labels"):
        jobs.inc(state="done", extra="x")


def test_names_are_validated():
    with pytest.raises(MetricsError, match="metric name"):
        Counter("bad-name", "x")
    with pytest.raises(MetricsError, match="label name"):
        Counter("ok_total", "x", ["bad-label"])
    with pytest.raises(MetricsError, match="label name"):
        Counter("ok_total", "x", ["__reserved"])


def test_a_name_can_only_be_registered_once():
    registry = Registry()
    registry.counter("jobs_total", "Jobs.")
    with pytest.raises(MetricsError, match="already registered"):
        registry.gauge("jobs_total", "Again.")


def test_label_values_are_escaped():
    gauge = Gauge("note", "n", ["text"])
    gauge.set(1, text='say "hi"\nback\\slash')
    assert 'note{text="say \\"hi\\"\\nback\\\\slash"} 1' in gauge.lines()


def test_gauges_go_both_ways_and_can_be_reset():
    gauge = Gauge("depth", "Queue depth.", ["queue"])
    gauge.set(5, queue="a")
    gauge.inc(2, queue="a")
    gauge.dec(3, queue="a")
    assert gauge.value(queue="a") == 4
    gauge.reset()
    assert gauge.lines() == ["# HELP depth Queue depth.", "# TYPE depth gauge"]


def test_numbers_are_rendered_the_way_prometheus_reads_them():
    gauge = Gauge("v", "v", ["k"])
    for key, value in [("int", 3.0), ("frac", 0.25), ("inf", float("inf")), ("neg", -2.0)]:
        gauge.set(value, k=key)
    lines = gauge.lines()
    assert 'v{k="int"} 3' in lines and 'v{k="frac"} 0.25' in lines
    assert 'v{k="inf"} +Inf' in lines and 'v{k="neg"} -2' in lines


def test_output_is_sorted_so_scrapes_can_be_compared():
    registry = Registry()
    registry.gauge("b_metric", "b").set(1)
    registry.gauge("a_metric", "a").set(2)
    text = registry.render()
    assert text.index("a_metric") < text.index("b_metric") and text.endswith("\n")


def test_collectors_refresh_gauges_on_every_render():
    registry = Registry()
    gauge = registry.gauge("size", "Size.")
    size = [1]
    registry.on_collect(lambda: gauge.set(size[0]))
    assert "size 1" in registry.render()
    size[0] = 7
    assert "size 7" in registry.render()


def test_a_counter_can_follow_a_total_kept_elsewhere():
    counter = Counter("seen_total", "Seen.")
    sync_counter(counter, 5)
    sync_counter(counter, 5)
    sync_counter(counter, 8)
    sync_counter(counter, 3)
    assert counter.value() == 8

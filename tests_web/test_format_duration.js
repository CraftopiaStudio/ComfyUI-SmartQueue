import { test } from "node:test";
import assert from "node:assert/strict";
import { formatDuration, formatEta, formatPauseStatus, formatStatus, tempLevel } from "../web/format_duration.js";

test("returns empty string for null", () => {
    assert.equal(formatDuration(null), "");
});

test("returns empty string for undefined", () => {
    assert.equal(formatDuration(undefined), "");
});

test("formats sub-minute durations as seconds", () => {
    assert.equal(formatDuration(45), "45s");
});

test("rounds fractional seconds", () => {
    assert.equal(formatDuration(45.6), "46s");
});

test("formats minute-plus durations as Xm Ys", () => {
    assert.equal(formatDuration(125), "2m 5s");
});

test("handles exactly one minute", () => {
    assert.equal(formatDuration(60), "1m 0s");
});

test("eta is empty when the backend has no estimate", () => {
    assert.equal(formatEta(null), "");
    assert.equal(formatEta(undefined), "");
});

test("eta under a minute says so instead of ~0m", () => {
    assert.equal(formatEta(0), "<1m");
    assert.equal(formatEta(59), "<1m");
});

test("eta rounds to whole minutes, no false seconds precision", () => {
    assert.equal(formatEta(14 * 60 + 20), "~14m");
    assert.equal(formatEta(14 * 60 + 40), "~15m");
});

test("eta past an hour shows hours and padded minutes", () => {
    assert.equal(formatEta(3600 + 5 * 60), "~1h 05m");
    assert.equal(formatEta(3 * 3600), "~3h 00m");
});

test("a manual pause says paused once", () => {
    assert.equal(formatPauseStatus(["Manually paused"]), "Paused manually");
});

test("an autopilot pause names its reason", () => {
    assert.equal(formatPauseStatus(["GPU too hot"]), "Paused: GPU too hot");
});

test("a manual pause on top of autopilot lists both without repeating itself", () => {
    assert.equal(formatPauseStatus(["Manually paused", "GPU too hot"]), "Paused: manually; GPU too hot");
});

test("status while running shows the time left", () => {
    assert.deepEqual(formatStatus({ is_paused: false, reasons: [], eta_seconds: 600 }),
        { paused: false, title: "Running", detail: "~10m left" });
});

test("status while running without an estimate has no detail", () => {
    assert.equal(formatStatus({ is_paused: false, reasons: [], eta_seconds: null }).detail, "");
});

test("status of a manual pause reads as paused by you", () => {
    assert.deepEqual(formatStatus({ is_paused: true, reasons: ["Manually paused"], eta_seconds: 600 }),
        { paused: true, title: "Paused", detail: "by you" });
});

test("status of an autopilot pause keeps the reason", () => {
    assert.equal(formatStatus({ is_paused: true, reasons: ["Manually paused", "GPU too hot"] }).detail,
        "by you; GPU too hot");
});

test("temperature turns warm just below the autopilot limit", () => {
    assert.equal(tempLevel(75, true, 80), "warm");
    assert.equal(tempLevel(74, true, 80), "ok");
});

test("temperature never turns warm while the rule is off", () => {
    assert.equal(tempLevel(90, false, 80), "ok");
});

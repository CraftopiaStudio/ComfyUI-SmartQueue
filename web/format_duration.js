export function formatDuration(seconds) {
    if (seconds === null || seconds === undefined) return "";
    const total = Math.round(seconds);
    if (total < 60) return `${total}s`;
    return `${Math.floor(total / 60)}m ${total % 60}s`;
}

// The queue estimate is a median times a job count, so seconds would be false
// precision. Rounded minutes decide the unit, so 59m40s reads as ~1h 00m.
export function formatEta(seconds) {
    if (seconds === null || seconds === undefined) return "";
    if (seconds < 60) return "<1m";
    const minutes = Math.round(seconds / 60);
    if (minutes < 60) return `~${minutes}m`;
    return `~${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, "0")}m`;
}

// The backend's manual reason already says "paused", so prefixing it would say
// it twice.
export function formatPauseStatus(reasons) {
    const list = reasons.map((reason) => (reason === "Manually paused" ? "manually" : reason));
    if (list.length === 1 && list[0] === "manually") return "Paused manually";
    return `Paused: ${list.join("; ")}`;
}

export function formatStatus({ is_paused: paused, reasons, eta_seconds: etaSeconds }) {
    if (paused) {
        const detail = reasons.map((reason) => (reason === "Manually paused" ? "by you" : reason)).join("; ");
        return { paused: true, title: "Paused", detail };
    }
    // No time left while paused: the clock only starts again on resume.
    const eta = formatEta(etaSeconds);
    return { paused: false, title: "Running", detail: eta ? `${eta} left` : "" };
}

// Warns a few degrees before the autopilot would pause, and only when that rule
// is on: without a limit there is no temperature that means anything here.
export function tempLevel(tempC, ruleEnabled, pauseTempC) {
    return ruleEnabled && tempC >= pauseTempC - 5 ? "warm" : "ok";
}

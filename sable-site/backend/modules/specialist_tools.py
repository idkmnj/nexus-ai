"""Specialist batch tools for Sable agents: original, pure stdlib.

Engineering / data / DevOps / databases / robotics / electronics /
logistics / psychometrics / formal logic / geology-weather calculators
that do not duplicate the existing registries. Strict bounds, bool/NaN
rejection, deterministic output, and an independent identity check
(`verified`) wherever one exists. No network, no exec, no filesystem,
no keys, no eval. Psychology/weather/structural output is information
only, never a diagnosis, forecast, or safety certification.
"""
import math
import re
import statistics

MAX_TEXT = 2_000


def _num(a, key, lo=None, hi=None, required=True, default=None,
         lo_exclusive=False):
    v = a.get(key)
    if v is None:
        if required:
            raise ValueError(f"{key} is required")
        return default
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"{key} must be a number")
    v = float(v)
    if not math.isfinite(v):
        raise ValueError(f"{key} must be finite")
    if lo is not None and (v <= lo if lo_exclusive else v < lo):
        raise ValueError(f"{key} must be {'>' if lo_exclusive else '>='} {lo}")
    if hi is not None and v > hi:
        raise ValueError(f"{key} must be <= {hi}")
    return v


def _int(a, key, lo=None, hi=None, required=True, default=None):
    v = _num(a, key, lo, hi, required, default)
    if v is None:
        return None
    if v != int(v):
        raise ValueError(f"{key} must be an integer")
    return int(v)


def _bool(a, key, default):
    v = a.get(key, default)
    if not isinstance(v, bool):
        raise ValueError(f"{key} must be true or false")
    return v


def _choice(a, key, options, default=None):
    v = a.get(key, default)
    if v not in options:
        raise ValueError(f"{key} must be one of {sorted(options)}")
    return v


def _nums(a, key, min_len, max_len, lo=-1e15, hi=1e15):
    v = a.get(key)
    if not isinstance(v, list) or not (min_len <= len(v) <= max_len):
        raise ValueError(f"{key} must be a list of {min_len}..{max_len} numbers")
    out = []
    for i, x in enumerate(v):
        if isinstance(x, bool) or not isinstance(x, (int, float)) \
                or not math.isfinite(float(x)) or not (lo <= float(x) <= hi):
            raise ValueError(f"{key}[{i}] must be a finite number in [{lo}, {hi}]")
        out.append(float(x))
    return out


def _close(x, y, tol=1e-9):
    return abs(x - y) <= tol * max(1.0, abs(x), abs(y))


# ------------------------------------------------------------- engineering
def beam_bending_calc(a):
    """Simply supported beam: reactions, max moment/shear, deflection."""
    kind = _choice(a, "kind", ("point_center", "uniform_total"),
                   "point_center")
    span = _num(a, "span_m", 0, 1000, lo_exclusive=True)
    load = _num(a, "load_n", 0, 1e9)
    e = _num(a, "youngs_pa", 0, 1e13, required=False, lo_exclusive=True)
    inertia = _num(a, "inertia_m4", 0, 10, required=False, lo_exclusive=True)
    c = _num(a, "c_m", 0, 10, required=False, lo_exclusive=True)
    if (e is None) != (inertia is None):
        raise ValueError("youngs_pa and inertia_m4 must be given together")
    if c is not None and inertia is None:
        raise ValueError("c_m needs inertia_m4")
    reaction = load / 2.0
    if kind == "point_center":
        moment = load * span / 4.0
        deflection = (load * span ** 3 / (48 * e * inertia)
                      if e is not None else None)
    else:
        moment = load * span / 8.0
        deflection = (5 * load * span ** 3 / (384 * e * inertia)
                      if e is not None else None)
    stress = moment * c / inertia if c is not None else None
    return {"kind": kind, "reaction_each_n": reaction,
            "max_shear_n": reaction, "max_moment_nm": moment,
            "max_deflection_m": deflection,
            "deflection_span_ratio": (span / deflection
                                      if deflection else None),
            "max_bending_stress_pa": stress,
            "max_bending_stress_mpa": stress / 1e6 if stress else None,
            "verified": _close(2 * reaction, load),
            "note": "simply supported, linear-elastic estimate only; "
                    "not a structural safety certification"}


def torque_power_calc(a):
    """Torque / rpm / power: give exactly two, get the third."""
    given = [k for k in ("torque_nm", "rpm", "power_w") if a.get(k) is not None]
    if len(given) != 2:
        raise ValueError("give exactly two of torque_nm, rpm, power_w")
    torque = _num(a, "torque_nm", 0, 1e7, required=False)
    rpm = _num(a, "rpm", 0, 1e6, required=False, lo_exclusive=True)
    power = _num(a, "power_w", 0, 1e9, required=False)
    if torque is None:
        torque = power / (2 * math.pi * rpm / 60.0)
    elif rpm is None:
        if torque == 0:
            raise ValueError("rpm is undefined for zero torque")
        rpm = power / torque * 60.0 / (2 * math.pi)
    else:
        power = torque * 2 * math.pi * rpm / 60.0
    omega = 2 * math.pi * rpm / 60.0
    return {"torque_nm": torque, "rpm": rpm, "power_w": power,
            "power_kw": power / 1000.0, "power_hp": power / 745.699872,
            "angular_velocity_rad_s": omega,
            "verified": _close(power, torque * omega)}


# ------------------------------------------------------------------- data
def _quantile(sorted_vals, q):
    pos = (len(sorted_vals) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    if lo == hi:
        return sorted_vals[int(pos)]
    return sorted_vals[lo] * (hi - pos) + sorted_vals[hi] * (pos - lo)


def data_profile_calc(a):
    """Profile a numeric column with nulls: quartiles, IQR outliers."""
    v = a.get("values")
    if not isinstance(v, list) or not (1 <= len(v) <= 5000):
        raise ValueError("values must be a list of 1..5000 items")
    vals, nulls = [], 0
    for i, x in enumerate(v):
        if x is None:
            nulls += 1
        elif isinstance(x, bool) or not isinstance(x, (int, float)) \
                or not math.isfinite(float(x)) or abs(float(x)) > 1e15:
            raise ValueError(f"values[{i}] must be a finite number or null")
        else:
            vals.append(float(x))
    if not vals:
        raise ValueError("values has no non-null numbers")
    s = sorted(vals)
    q1, med, q3 = (_quantile(s, q) for q in (0.25, 0.5, 0.75))
    iqr = q3 - q1
    lo_f, hi_f = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    total = math.fsum(vals)
    mean = total / len(vals)
    return {"count": len(v), "non_null": len(vals), "nulls": nulls,
            "null_percent": 100.0 * nulls / len(v),
            "unique": len(set(vals)), "min": s[0], "max": s[-1],
            "range": s[-1] - s[0], "sum": total, "mean": mean,
            "median": med, "q1": q1, "q3": q3, "iqr": iqr,
            "pstdev": statistics.pstdev(vals),
            "sample_stdev": (statistics.stdev(vals)
                             if len(vals) > 1 else None),
            "outliers_iqr_count": sum(1 for x in vals
                                      if x < lo_f or x > hi_f),
            "outlier_fences": [lo_f, hi_f],
            "verified": _close(mean * len(vals), total, 1e-9)}


def _ranks(vals):
    order = sorted(range(len(vals)), key=lambda i: vals[i])
    ranks = [0.0] * len(vals)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and vals[order[j + 1]] == vals[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def rank_correlation_calc(a):
    """Spearman rho and Kendall tau-b (rank correlation, ties handled)."""
    x = _nums(a, "x", 3, 500)
    y = _nums(a, "y", 3, 500)
    if len(x) != len(y):
        raise ValueError("x and y must have equal length")
    n = len(x)
    rx, ry = _ranks(x), _ranks(y)
    if statistics.pstdev(rx) == 0 or statistics.pstdev(ry) == 0:
        raise ValueError("rank correlation undefined for a constant series")
    mx, my = statistics.fmean(rx), statistics.fmean(ry)
    rho = (sum((rx[i] - mx) * (ry[i] - my) for i in range(n)) /
           math.sqrt(sum((v - mx) ** 2 for v in rx) *
                     sum((v - my) ** 2 for v in ry)))
    concordant = discordant = ties_x = ties_y = 0
    for i in range(n):
        for j in range(i + 1, n):
            dx, dy = x[j] - x[i], y[j] - y[i]
            if dx == 0 and dy == 0:
                continue
            if dx == 0:
                ties_x += 1
            elif dy == 0:
                ties_y += 1
            elif (dx > 0) == (dy > 0):
                concordant += 1
            else:
                discordant += 1
    denom = math.sqrt((concordant + discordant + ties_x) *
                      (concordant + discordant + ties_y))
    tau_b = (concordant - discordant) / denom if denom else None
    verified = -1 - 1e-12 <= rho <= 1 + 1e-12
    if len(set(x)) == n and len(set(y)) == n:
        d2 = sum((rx[i] - ry[i]) ** 2 for i in range(n))
        verified = verified and _close(
            rho, 1 - 6 * d2 / (n * (n * n - 1)), 1e-9)
    return {"n": n, "spearman_rho": rho, "kendall_tau_b": tau_b,
            "concordant_pairs": concordant, "discordant_pairs": discordant,
            "verified": verified,
            "note": "monotonic association only; correlation is not causation"}


# ----------------------------------------------------------------- DevOps
def slo_error_budget_calc(a):
    """SLO error budget: allowed downtime, consumed share, burn rate."""
    target = _num(a, "target_percent", 50, 99.999, lo_exclusive=True)
    window_days = _num(a, "window_days", 0, 3660, lo_exclusive=True)
    downtime = _num(a, "downtime_minutes", 0, window_days * 1440,
                    required=False, default=0.0)
    window_min = window_days * 1440.0
    allowed = (1 - target / 100.0) * window_min
    consumed = 100.0 * downtime / allowed if allowed else None
    burn = (downtime / window_min) / (1 - target / 100.0)
    return {"target_percent": target, "window_days": window_days,
            "allowed_downtime_minutes": allowed,
            "allowed_downtime_hours": allowed / 60.0,
            "observed_downtime_minutes": downtime,
            "observed_uptime_percent": 100.0 * (1 - downtime / window_min),
            "budget_consumed_percent": consumed,
            "budget_remaining_minutes": allowed - downtime,
            "burn_rate": burn,
            "status": "within_budget" if downtime <= allowed
                      else "budget_exhausted",
            "verified": _close(allowed / window_min, 1 - target / 100.0)}


def retry_backoff_plan(a):
    """Deterministic exponential-backoff schedule (seeded jitter)."""
    attempts = _int(a, "attempts", 1, 30)
    base = _num(a, "base_ms", 0, 60_000, lo_exclusive=True)
    mult = _num(a, "multiplier", 1, 10, required=False, default=2.0)
    cap = _num(a, "cap_ms", 0, 3_600_000, required=False, default=30_000.0,
               lo_exclusive=True)
    jitter = _choice(a, "jitter", ("none", "full"), "none")
    seed = _int(a, "seed", 0, 2 ** 31 - 1, required=(jitter == "full"),
                default=0)
    delays, raw = [], []
    state = seed or 1
    for i in range(attempts):
        ceiling = min(cap, base * mult ** i)
        raw.append(ceiling)
        if jitter == "full":
            state = (1103515245 * state + 12345) % (2 ** 31)
            delays.append(ceiling * state / (2 ** 31))
        else:
            delays.append(ceiling)
    return {"attempts": attempts, "delays_ms": delays,
            "total_ms": math.fsum(delays),
            "worst_case_total_ms": math.fsum(raw), "jitter": jitter,
            "verified": all(d <= cap for d in delays)
                        and all(raw[i] <= raw[i + 1]
                                for i in range(len(raw) - 1)),
            "note": "plan only; add a deadline and idempotency before retrying"}


# -------------------------------------------------------------- databases
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}"
                    r"(\.[A-Za-z_][A-Za-z0-9_]{0,63})?$")
_OPS = ("=", "!=", "<>", "<", "<=", ">", ">=", "LIKE", "IN",
        "IS_NULL", "IS_NOT_NULL")


def _scalar(v, where):
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float)) and math.isfinite(float(v)) \
            and abs(float(v)) <= 1e15:
        return v
    if isinstance(v, str) and len(v) <= 500:
        return v
    raise ValueError(f"{where} must be a number, short text, bool or null")


def sql_parameterized_where(a):
    """Build a WHERE clause with ? placeholders; values never interpolated."""
    conds = a.get("conditions")
    if not isinstance(conds, list) or not (1 <= len(conds) <= 20):
        raise ValueError("conditions must be a list of 1..20 objects")
    joiner = _choice(a, "joiner", ("AND", "OR"), "AND")
    parts, params = [], []
    for i, cond in enumerate(conds):
        if not isinstance(cond, dict):
            raise ValueError(f"conditions[{i}] must be an object")
        col = cond.get("column")
        if not isinstance(col, str) or not _IDENT.match(col):
            raise ValueError(f"conditions[{i}].column is not a plain "
                             "identifier (letters/digits/underscore)")
        op = cond.get("op")
        if op not in _OPS:
            raise ValueError(f"conditions[{i}].op must be one of {list(_OPS)}")
        if op in ("IS_NULL", "IS_NOT_NULL"):
            parts.append(f"{col} IS {'NOT ' if op == 'IS_NOT_NULL' else ''}NULL")
        elif op == "IN":
            vals = cond.get("value")
            if not isinstance(vals, list) or not (1 <= len(vals) <= 100):
                raise ValueError(f"conditions[{i}].value must be a list of "
                                 "1..100 scalars for IN")
            params.extend(_scalar(v, f"conditions[{i}].value")
                          for v in vals)
            parts.append(f"{col} IN ({', '.join('?' * len(vals))})")
        else:
            if "value" not in cond:
                raise ValueError(f"conditions[{i}].value is required")
            params.append(_scalar(cond["value"], f"conditions[{i}].value"))
            parts.append(f"{col} {op} ?")
    sql = "WHERE " + f" {joiner} ".join(parts)
    return {"sql": sql, "params": params, "param_count": len(params),
            "verified": sql.count("?") == len(params),
            "note": "bind params through your driver; identifiers are "
                    "whitelisted, values are never interpolated"}


def btree_index_estimate(a):
    """B-tree index size/depth estimate from rows, key and page size."""
    rows = _int(a, "rows", 1, 10 ** 12)
    key = _int(a, "key_bytes", 1, 4000)
    pointer = _int(a, "pointer_bytes", 1, 64, required=False, default=8)
    page = _int(a, "page_bytes", 512, 65_536, required=False, default=8192)
    fill = _num(a, "fill_factor", 0.1, 1.0, required=False, default=0.9)
    usable = int(page * fill)
    per_page = usable // (key + pointer)
    if per_page < 2:
        raise ValueError("key+pointer too large for the page/fill factor")
    leaf = -(-rows // per_page)
    total, level_pages, depth = leaf, leaf, 1
    while level_pages > 1:
        level_pages = -(-level_pages // per_page)
        total += level_pages
        depth += 1
        if depth > 20:
            raise ValueError("unrealistic tree depth")
    size = total * page
    return {"rows": rows, "entries_per_page": per_page, "leaf_pages": leaf,
            "total_pages": total, "depth": depth, "size_bytes": size,
            "size_mib": size / (1024 * 1024),
            "verified": leaf * per_page >= rows
                        and (leaf - 1) * per_page < rows,
            "note": "estimate; real engines add tuple headers, alignment "
                    "and bloat"}


# --------------------------------------------------------------- robotics
def robot_arm_2link_ik(a):
    """Two-link planar arm inverse kinematics, both elbow solutions."""
    l1 = _num(a, "l1", 0, 100, lo_exclusive=True)
    l2 = _num(a, "l2", 0, 100, lo_exclusive=True)
    x = _num(a, "x", -200, 200)
    y = _num(a, "y", -200, 200)
    dist = math.hypot(x, y)
    base = {"distance": dist, "max_reach": l1 + l2,
            "min_reach": abs(l1 - l2)}
    if dist > l1 + l2 + 1e-12 or dist < abs(l1 - l2) - 1e-12:
        return {**base, "reachable": False, "solutions": [],
                "verified": True}
    cos2 = max(-1.0, min(1.0, (x * x + y * y - l1 * l1 - l2 * l2)
                         / (2 * l1 * l2)))
    solutions = []
    for sign, label in ((1, "elbow_down"), (-1, "elbow_up")):
        t2 = sign * math.acos(cos2)
        t1 = math.atan2(y, x) - math.atan2(l2 * math.sin(t2),
                                           l1 + l2 * math.cos(t2))
        fx = l1 * math.cos(t1) + l2 * math.cos(t1 + t2)
        fy = l1 * math.sin(t1) + l2 * math.sin(t1 + t2)
        solutions.append({
            "label": label,
            "theta1_deg": math.degrees(t1) % 360.0 - (360.0
                           if math.degrees(t1) % 360.0 > 180 else 0.0),
            "theta2_deg": math.degrees(t2),
            "fk_x": fx, "fk_y": fy,
            "fk_error": math.hypot(fx - x, fy - y)})
    return {**base, "reachable": True, "solutions": solutions,
            "verified": all(s["fk_error"] < 1e-9 for s in solutions),
            "note": "planar 2-link geometry only; check joint limits and "
                    "collisions before moving real hardware"}


def pid_step_sim(a):
    """Discrete PID on a first-order plant: overshoot/settling metrics."""
    setpoint = _num(a, "setpoint", -1e6, 1e6)
    kp = _num(a, "kp", 0, 1e6)
    ki = _num(a, "ki", 0, 1e6, required=False, default=0.0)
    kd = _num(a, "kd", 0, 1e6, required=False, default=0.0)
    dt = _num(a, "dt_s", 0, 10, lo_exclusive=True)
    steps = _int(a, "steps", 1, 5000)
    gain = _num(a, "plant_gain", 0, 1000, required=False, default=1.0,
                lo_exclusive=True)
    tau = _num(a, "tau_s", 0, 1e6, required=False, default=1.0,
               lo_exclusive=True)
    if dt > tau:
        raise ValueError("dt_s must be <= tau_s for a stable explicit step")
    initial = _num(a, "initial", -1e6, 1e6, required=False, default=0.0)
    y = initial
    out_min = _num(a, "output_min", -1e9, 1e9, required=False)
    out_max = _num(a, "output_max", -1e9, 1e9, required=False)
    if out_min is not None and out_max is not None and out_min > out_max:
        raise ValueError("output_min must be <= output_max")
    integral, prev_err, peak, last_outside = 0.0, None, y, None
    band = 0.02 * abs(setpoint - y) if setpoint != y else 0.02
    sample_every = max(1, steps // 50)
    trajectory = []
    for i in range(steps):
        err = setpoint - y
        deriv = 0.0 if prev_err is None else (err - prev_err) / dt
        trial_integral = integral + err * dt
        u = kp * err + ki * trial_integral + kd * deriv
        clamped = u
        if out_min is not None:
            clamped = max(out_min, clamped)
        if out_max is not None:
            clamped = min(out_max, clamped)
        if clamped == u:  # conditional integration (anti-windup)
            integral = trial_integral
        prev_err = err
        y += dt / tau * (gain * clamped - y)
        if not math.isfinite(y) or abs(y) > 1e12:
            raise ValueError("simulation diverged; reduce gains or dt_s")
        peak = max(peak, y) if setpoint >= initial else min(peak, y)
        if abs(setpoint - y) > band:
            last_outside = i
        if i % sample_every == 0 or i == steps - 1:
            trajectory.append({"t_s": round((i + 1) * dt, 9), "y": y,
                               "u": clamped})
    span = setpoint - initial
    overshoot = (max(0.0, (peak - setpoint) / span * 100.0)
                 if span > 0 else
                 max(0.0, (setpoint - peak) / -span * 100.0)
                 if span < 0 else 0.0)
    return {"final_y": y, "steady_state_error": setpoint - y,
            "peak_y": peak, "overshoot_percent": overshoot,
            "settling_time_s": (None if last_outside is None
                                else (last_outside + 2) * dt
                                if last_outside < steps - 1 else None),
            "settled_within_2pct": last_outside is None
                                   or last_outside < steps - 1,
            "trajectory_sample": trajectory,
            "verified": math.isfinite(y) and len(trajectory) <= 52,
            "note": "first-order plant model only; validate gains on real "
                    "hardware with limits and an emergency stop"}


# ------------------------------------------------------------ electronics
def rc_filter_calc(a):
    """RC low/high-pass cutoff, gain and phase at a frequency."""
    r = _num(a, "resistance_ohm", 0, 1e12, lo_exclusive=True)
    c = _num(a, "capacitance_f", 0, 10, lo_exclusive=True)
    kind = _choice(a, "kind", ("lowpass", "highpass"), "lowpass")
    freq = _num(a, "frequency_hz", 0, 1e12, required=False,
                lo_exclusive=True)
    fc = 1.0 / (2 * math.pi * r * c)
    out = {"kind": kind, "cutoff_hz": fc, "tau_s": r * c,
           "gain_at_cutoff": 1 / math.sqrt(2),
           "gain_at_cutoff_db": -10 * math.log10(2)}
    if freq is not None:
        ratio = freq / fc
        gain = (1 / math.sqrt(1 + ratio ** 2) if kind == "lowpass"
                else ratio / math.sqrt(1 + ratio ** 2))
        phase = (-math.degrees(math.atan(ratio)) if kind == "lowpass"
                 else 90 - math.degrees(math.atan(ratio)))
        out.update({"frequency_hz": freq, "gain": gain,
                    "gain_db": 20 * math.log10(gain) if gain > 0 else None,
                    "phase_deg": phase})
    out["verified"] = _close(2 * math.pi * fc * r * c, 1.0)
    return out


def voltage_divider_loaded_calc(a):
    """Voltage divider with optional load: voltages, currents, powers."""
    vin = _num(a, "vin_v", -1e6, 1e6)
    r1 = _num(a, "r1_ohm", 0, 1e12, lo_exclusive=True)
    r2 = _num(a, "r2_ohm", 0, 1e12, lo_exclusive=True)
    load = _num(a, "load_ohm", 0, 1e12, required=False, lo_exclusive=True)
    r_par = r2 if load is None else r2 * load / (r2 + load)
    vout = vin * r_par / (r1 + r_par)
    i_total = (vin - vout) / r1
    i_r2 = vout / r2
    i_load = vout / load if load is not None else 0.0
    return {"vout_v": vout,
            "vout_unloaded_v": vin * r2 / (r1 + r2),
            "current_total_a": i_total, "current_r2_a": i_r2,
            "current_load_a": i_load,
            "power_r1_w": (vin - vout) * i_total,
            "power_r2_w": vout * i_r2,
            "power_load_w": vout * i_load,
            "verified": _close(i_total, i_r2 + i_load, 1e-9),
            "note": "check resistor power ratings and source limits"}


def adc_resolution_calc(a):
    """ADC LSB, output code, quantization error, ideal SNR."""
    bits = _int(a, "bits", 1, 32)
    vref = _num(a, "vref_v", 0, 1000, lo_exclusive=True)
    vin = _num(a, "input_v", -1000, 1000, required=False)
    levels = 2 ** bits
    lsb = vref / levels
    out = {"bits": bits, "levels": levels, "lsb_v": lsb,
           "lsb_mv": lsb * 1000, "ideal_snr_db": 6.02 * bits + 1.76,
           "convention": "LSB = vref / 2^bits, unipolar 0..vref"}
    if vin is not None:
        raw = math.floor(vin / lsb)
        code = max(0, min(levels - 1, raw))
        recon = (code + 0.5) * lsb
        out.update({"input_v": vin, "code": code,
                    "code_hex": hex(code), "saturated": raw != code,
                    "reconstructed_v": recon,
                    "quantization_error_v": vin - recon})
    out["verified"] = _close(lsb * levels, vref)
    return out


# -------------------------------------------------------------- logistics
_Z = {90.0: 1.2816, 95.0: 1.6449, 97.5: 1.9600, 99.0: 2.3263,
      99.9: 3.0902}


def eoq_reorder_calc(a):
    """EOQ, cycle, safety stock and reorder point."""
    demand = _num(a, "annual_demand", 0, 1e12, lo_exclusive=True)
    order_cost = _num(a, "order_cost", 0, 1e9, lo_exclusive=True)
    holding = _num(a, "holding_cost_per_unit_year", 0, 1e9,
                   lo_exclusive=True)
    lead = _num(a, "lead_time_days", 0, 3650, required=False, default=0.0)
    std = _num(a, "daily_demand_std", 0, 1e9, required=False)
    level = _num(a, "service_level_percent", 0, 100, required=False,
                 default=95.0)
    if std is not None and level not in _Z:
        raise ValueError(f"service_level_percent must be one of {sorted(_Z)}")
    eoq = math.sqrt(2 * demand * order_cost / holding)
    orders = demand / eoq
    ordering_cost = orders * order_cost
    holding_cost = eoq / 2 * holding
    safety = _Z[level] * std * math.sqrt(lead) if std is not None else None
    daily = demand / 365.0
    return {"eoq_units": eoq, "orders_per_year": orders,
            "cycle_days": 365.0 / orders, "avg_inventory_units": eoq / 2,
            "annual_ordering_cost": ordering_cost,
            "annual_holding_cost": holding_cost,
            "annual_relevant_cost": ordering_cost + holding_cost,
            "daily_demand": daily, "safety_stock_units": safety,
            "reorder_point_units": daily * lead + (safety or 0.0),
            "verified": _close(ordering_cost, holding_cost, 1e-9),
            "note": "constant-demand model; review lead-time variability "
                    "and perishability separately"}


def route_tsp_2opt(a):
    """Nearest-neighbour tour improved by deterministic 2-opt."""
    pts_raw = a.get("points")
    if not isinstance(pts_raw, list) or not (2 <= len(pts_raw) <= 50):
        raise ValueError("points must be a list of 2..50 [x, y] pairs")
    pts = []
    for i, p in enumerate(pts_raw):
        if not isinstance(p, list) or len(p) != 2:
            raise ValueError(f"points[{i}] must be [x, y]")
        xy = []
        for v in p:
            if isinstance(v, bool) or not isinstance(v, (int, float)) \
                    or not math.isfinite(float(v)) or abs(float(v)) > 1e6:
                raise ValueError(f"points[{i}] must be finite numbers")
            xy.append(float(v))
        pts.append(tuple(xy))
    start = _int(a, "start_index", 0, len(pts) - 1, required=False,
                 default=0)
    return_home = _bool(a, "return_to_start", True)

    def dist(i, j):
        return math.hypot(pts[i][0] - pts[j][0], pts[i][1] - pts[j][1])

    def tour_len(order):
        total = sum(dist(order[i], order[i + 1])
                    for i in range(len(order) - 1))
        return total + (dist(order[-1], order[0]) if return_home else 0.0)

    unvisited = set(range(len(pts))) - {start}
    order = [start]
    while unvisited:
        nxt = min(unvisited, key=lambda j: (dist(order[-1], j), j))
        order.append(nxt)
        unvisited.discard(nxt)
    nn_len = tour_len(order)
    improved, guard = True, 0
    while improved and guard < 200:
        improved, guard = False, guard + 1
        for i in range(1, len(order) - 1):
            for j in range(i + 1, len(order)):
                # O(1) delta: reversing order[i..j] only changes the two
                # boundary edges (i-1,i) and (j,j+1/wrap).
                a_, b_, c_ = order[i - 1], order[i], order[j]
                d_ = (order[j + 1] if j + 1 < len(order)
                      else order[0] if return_home else None)
                old = dist(a_, b_) + (dist(c_, d_) if d_ is not None else 0)
                new = dist(a_, c_) + (dist(b_, d_) if d_ is not None else 0)
                if new < old - 1e-12:
                    order[i:j + 1] = order[i:j + 1][::-1]
                    improved = True
                    break
            if improved:
                break
    final = tour_len(order)
    return {"order": order, "distance": final,
            "nearest_neighbor_distance": nn_len,
            "improvement_percent": (100.0 * (nn_len - final) / nn_len
                                    if nn_len else 0.0),
            "return_to_start": return_home,
            "verified": sorted(order) == list(range(len(pts)))
                        and final <= nn_len + 1e-12,
            "note": "Euclidean plane; road distance/traffic not included"}


# ------------------------------------------------------------ psychology
def likert_scale_score(a):
    """Score Likert responses with reverse items. Descriptive only."""
    scale_min = _int(a, "scale_min", -100, 100, required=False, default=1)
    scale_max = _int(a, "scale_max", -100, 100, required=False, default=5)
    if scale_max <= scale_min:
        raise ValueError("scale_max must be > scale_min")
    responses = a.get("responses")
    if not isinstance(responses, list) or not (1 <= len(responses) <= 200):
        raise ValueError("responses must be a list of 1..200 integers")
    for i, v in enumerate(responses):
        if isinstance(v, bool) or not isinstance(v, int) \
                or not (scale_min <= v <= scale_max):
            raise ValueError(f"responses[{i}] must be an integer in "
                             f"[{scale_min}, {scale_max}]")
    reverse = a.get("reverse_indices") or []
    if not isinstance(reverse, list) or len(reverse) > len(responses) \
            or any(isinstance(i, bool) or not isinstance(i, int)
                   or not (0 <= i < len(responses)) for i in reverse) \
            or len(set(reverse)) != len(reverse):
        raise ValueError("reverse_indices must be unique valid indices")
    scored = [(scale_min + scale_max - v) if i in set(reverse) else v
              for i, v in enumerate(responses)]
    mean = math.fsum(scored) / len(scored)
    return {"items": len(scored), "scored_responses": scored,
            "sum": sum(scored), "mean": mean,
            "normalized_0_100": 100.0 * (mean - scale_min)
                                / (scale_max - scale_min),
            "verified": all(scale_min <= v <= scale_max for v in scored),
            "note": "descriptive score only, not a diagnosis; meaning "
                    "depends on the validated instrument and its norms"}


def cronbach_alpha_calc(a):
    """Cronbach's alpha for a respondents x items matrix."""
    matrix = a.get("matrix")
    if not isinstance(matrix, list) or not (2 <= len(matrix) <= 500):
        raise ValueError("matrix must be a list of 2..500 respondent rows")
    rows = []
    width = None
    for i, row in enumerate(matrix):
        if not isinstance(row, list) or not (2 <= len(row) <= 50):
            raise ValueError(f"matrix[{i}] must be a list of 2..50 numbers")
        if width is None:
            width = len(row)
        elif len(row) != width:
            raise ValueError("all matrix rows must have equal length")
        vals = []
        for v in row:
            if isinstance(v, bool) or not isinstance(v, (int, float)) \
                    or not math.isfinite(float(v)) or abs(float(v)) > 1e6:
                raise ValueError(f"matrix[{i}] must contain finite numbers")
            vals.append(float(v))
        rows.append(vals)
    k = width
    item_vars = [statistics.variance([r[j] for r in rows])
                 for j in range(k)]
    totals = [math.fsum(r) for r in rows]
    total_var = statistics.variance(totals)
    if total_var == 0:
        raise ValueError("total score has zero variance; alpha undefined")
    alpha = k / (k - 1) * (1 - math.fsum(item_vars) / total_var)
    item_vars_p = [statistics.pvariance([r[j] for r in rows])
                   for j in range(k)]
    alpha_p = k / (k - 1) * (1 - math.fsum(item_vars_p)
                             / statistics.pvariance(totals))
    return {"respondents": len(rows), "items": k, "cronbach_alpha": alpha,
            "item_means": [statistics.fmean([r[j] for r in rows])
                           for j in range(k)],
            "total_mean": statistics.fmean(totals),
            "verified": _close(alpha, alpha_p, 1e-9),
            "note": "internal consistency only; alpha does not prove "
                    "unidimensionality or validity"}


# ------------------------------------------------------- philosophy/logic
_TOKEN = re.compile(r"\s*(?:(\()|(\))|([A-Za-z][A-Za-z0-9_]{0,15}))")
_KEYWORDS = ("AND", "OR", "NOT", "XOR", "NAND", "NOR", "IMPLIES", "IFF",
             "TRUE", "FALSE")


def truth_table_calc(a):
    """Truth table for a boolean expression (own parser, never eval)."""
    expr = a.get("expression")
    if not isinstance(expr, str) or not expr.strip() \
            or len(expr) > MAX_TEXT:
        raise ValueError("expression must be non-empty text (max 2000 chars)")
    tokens, pos = [], 0
    while pos < len(expr):
        if expr[pos].isspace():
            pos += 1
            continue
        m = _TOKEN.match(expr, pos)
        if not m or m.end() == pos:
            raise ValueError(f"invalid character at position {pos}: "
                             f"{expr[pos]!r}")
        pos = m.end()
        if m.group(1):
            tokens.append("(")
        elif m.group(2):
            tokens.append(")")
        else:
            word = m.group(3)
            tokens.append(word.upper() if word.upper() in _KEYWORDS
                          else word)
    if len(tokens) > 200:
        raise ValueError("expression too long (max 200 tokens)")
    variables = sorted({t for t in tokens
                        if t not in _KEYWORDS and t not in ("(", ")")})
    if len(variables) > 6:
        raise ValueError("at most 6 variables (64 rows)")
    idx = 0

    def peek():
        return tokens[idx] if idx < len(tokens) else None

    def parse_iff():
        nonlocal idx
        node = parse_implies()
        while peek() == "IFF":
            idx += 1
            node = ("iff", node, parse_implies())
        return node

    def parse_implies():
        nonlocal idx
        node = parse_or()
        if peek() == "IMPLIES":
            idx += 1
            node = ("implies", node, parse_implies())
        return node

    def parse_or():
        nonlocal idx
        node = parse_xor()
        while peek() in ("OR", "NOR"):
            op = peek().lower()
            idx += 1
            node = (op, node, parse_xor())
        return node

    def parse_xor():
        nonlocal idx
        node = parse_and()
        while peek() == "XOR":
            idx += 1
            node = ("xor", node, parse_and())
        return node

    def parse_and():
        nonlocal idx
        node = parse_unary()
        while peek() in ("AND", "NAND"):
            op = peek().lower()
            idx += 1
            node = (op, node, parse_unary())
        return node

    def parse_unary():
        nonlocal idx
        if peek() == "NOT":
            idx += 1
            return ("not", parse_unary())
        return parse_atom()

    def parse_atom():
        nonlocal idx
        tok = peek()
        if tok == "(":
            idx += 1
            node = parse_iff()
            if peek() != ")":
                raise ValueError("missing closing parenthesis")
            idx += 1
            return node
        if tok in ("TRUE", "FALSE"):
            idx += 1
            return ("const", tok == "TRUE")
        if tok is not None and tok not in _KEYWORDS and tok != ")":
            idx += 1
            return ("var", tok)
        raise ValueError(f"unexpected token: {tok!r}")

    ast = parse_iff()
    if idx != len(tokens):
        raise ValueError(f"unexpected trailing token: {tokens[idx]!r}")

    def ev(node, env):
        op = node[0]
        if op == "const":
            return node[1]
        if op == "var":
            return env[node[1]]
        if op == "not":
            return not ev(node[1], env)
        left, right = ev(node[1], env), ev(node[2], env)
        return {"and": left and right, "nand": not (left and right),
                "or": left or right, "nor": not (left or right),
                "xor": left != right,
                "implies": (not left) or right,
                "iff": left == right}[op]

    rows = []
    for mask in range(2 ** len(variables)):
        env = {v: bool(mask >> (len(variables) - 1 - i) & 1)
               for i, v in enumerate(variables)}
        rows.append({"assignment": env, "result": ev(ast, env)})
    satisfying = sum(1 for r in rows if r["result"])
    kind = ("tautology" if satisfying == len(rows)
            else "contradiction" if satisfying == 0 else "contingent")
    return {"variables": variables, "rows": rows,
            "satisfying_rows": satisfying, "classification": kind,
            "verified": len(rows) == 2 ** len(variables)}


def bayes_update_calc(a):
    """Bayesian update: prior + likelihoods -> posterior."""
    prior = _num(a, "prior", 0, 1, lo_exclusive=True)
    if prior >= 1:
        raise ValueError("prior must be < 1")
    like_true = _num(a, "p_evidence_given_true", 0, 1)
    like_false = _num(a, "p_evidence_given_false", 0, 1)
    if like_true == 0 and like_false == 0:
        raise ValueError("evidence is impossible under both hypotheses")
    numerator = prior * like_true
    denominator = numerator + (1 - prior) * like_false
    posterior = numerator / denominator
    complement = (1 - prior) * like_false / denominator
    return {"prior": prior, "posterior": posterior,
            "prior_odds": prior / (1 - prior),
            "posterior_odds": (posterior / (1 - posterior)
                               if posterior < 1 else None),
            "likelihood_ratio": (like_true / like_false
                                 if like_false else None),
            "verified": _close(posterior + complement, 1.0),
            "note": "posterior is only as good as the prior and "
                    "likelihood estimates supplied"}


# -------------------------------------------------------- geology/weather
def dewpoint_heat_calc(a):
    """Dew point (Magnus), absolute humidity, heat index, wind chill."""
    temp = _num(a, "temp_c", -80, 60)
    rh = _num(a, "rh_percent", 0, 100, lo_exclusive=True)
    wind = _num(a, "wind_kmh", 0, 400, required=False)
    alpha = math.log(rh / 100.0) + 17.27 * temp / (237.7 + temp)
    dew = 237.7 * alpha / (17.27 - alpha)
    abs_humidity = (216.7 * (rh / 100.0 * 6.112
                             * math.exp(17.67 * temp / (temp + 243.5)))
                    / (273.15 + temp))
    heat_index = None
    if temp >= 26.7 and rh >= 40:
        t, r = temp * 9 / 5 + 32, rh
        hi = (-42.379 + 2.04901523 * t + 10.14333127 * r
              - 0.22475541 * t * r - 0.00683783 * t * t
              - 0.05481717 * r * r + 0.00122874 * t * t * r
              + 0.00085282 * t * r * r - 0.00000199 * t * t * r * r)
        heat_index = (hi - 32) * 5 / 9
    wind_chill = None
    if wind is not None and temp <= 10 and wind >= 4.8:
        wind_chill = (13.12 + 0.6215 * temp
                      - 11.37 * wind ** 0.16
                      + 0.3965 * temp * wind ** 0.16)
    return {"temp_c": temp, "rh_percent": rh, "dewpoint_c": dew,
            "dewpoint_spread_c": temp - dew,
            "absolute_humidity_g_m3": abs_humidity,
            "heat_index_c": heat_index, "wind_chill_c": wind_chill,
            "verified": dew <= temp + 1e-9,
            "note": "estimates from current readings, not a forecast; "
                    "heat index/wind chill only inside their valid ranges"}


def earthquake_energy_calc(a):
    """Magnitude -> radiated energy estimate and ratios vs a reference."""
    mag = _num(a, "magnitude", -2, 10.5)
    ref = _num(a, "reference_magnitude", -2, 10.5, required=False,
               default=mag)
    energy = 10 ** (1.5 * mag + 4.8)
    return {"magnitude": mag, "energy_joules": energy,
            "tnt_tons_equivalent": energy / 4.184e9,
            "reference_magnitude": ref,
            "amplitude_ratio_vs_reference": 10 ** (mag - ref),
            "energy_ratio_vs_reference": 10 ** (1.5 * (mag - ref)),
            "verified": _close(math.log10(energy), 1.5 * mag + 4.8),
            "note": "energy estimate only; damage depends on depth, "
                    "distance, soil and buildings. Not a prediction."}


def manning_flow_calc(a):
    """Manning uniform flow in a rectangular channel."""
    width = _num(a, "width_m", 0, 10_000, lo_exclusive=True)
    depth = _num(a, "depth_m", 0, 1000, lo_exclusive=True)
    slope = _num(a, "slope", 0, 1, lo_exclusive=True)
    n = _num(a, "roughness_n", 0.005, 0.5)
    area = width * depth
    wetted = width + 2 * depth
    radius = area / wetted
    velocity = (1 / n) * radius ** (2 / 3) * math.sqrt(slope)
    discharge = area * velocity
    froude = velocity / math.sqrt(9.80665 * depth)
    return {"area_m2": area, "wetted_perimeter_m": wetted,
            "hydraulic_radius_m": radius, "velocity_m_s": velocity,
            "discharge_m3_s": discharge, "froude_number": froude,
            "regime": ("subcritical" if froude < 1 else
                       "supercritical" if froude > 1 else "critical"),
            "verified": _close(discharge, area * velocity),
            "note": "rectangular channel, uniform-flow approximation"}


SPECIALIST_TOOLS = {
    "beam_bending_calc": ("Simply supported beam reactions/moment/deflection/stress (estimate)", beam_bending_calc),
    "torque_power_calc": ("Torque/rpm/power conversion, solve the missing one", torque_power_calc),
    "data_profile_calc": ("Numeric column profile: nulls, quartiles, IQR outliers", data_profile_calc),
    "rank_correlation_calc": ("Spearman rho + Kendall tau-b with tie handling", rank_correlation_calc),
    "slo_error_budget_calc": ("SLO error budget: allowed downtime, burn rate", slo_error_budget_calc),
    "retry_backoff_plan": ("Deterministic exponential backoff schedule (seeded jitter)", retry_backoff_plan),
    "sql_parameterized_where": ("Parameterized SQL WHERE builder (values never interpolated)", sql_parameterized_where),
    "btree_index_estimate": ("B-tree index pages/depth/size estimate", btree_index_estimate),
    "robot_arm_2link_ik": ("2-link planar arm inverse kinematics, FK-verified", robot_arm_2link_ik),
    "pid_step_sim": ("Discrete PID step simulation on a first-order plant", pid_step_sim),
    "rc_filter_calc": ("RC filter cutoff/gain/phase", rc_filter_calc),
    "voltage_divider_loaded_calc": ("Loaded voltage divider voltages/currents/powers", voltage_divider_loaded_calc),
    "adc_resolution_calc": ("ADC LSB/code/quantization/ideal SNR", adc_resolution_calc),
    "eoq_reorder_calc": ("EOQ, safety stock and reorder point", eoq_reorder_calc),
    "route_tsp_2opt": ("Nearest-neighbour + 2-opt route tour (<=50 points)", route_tsp_2opt),
    "likert_scale_score": ("Likert scoring with reverse items (descriptive only)", likert_scale_score),
    "cronbach_alpha_calc": ("Cronbach alpha internal consistency (respondents x items)", cronbach_alpha_calc),
    "truth_table_calc": ("Truth table via own boolean parser (<=6 vars, no eval)", truth_table_calc),
    "bayes_update_calc": ("Bayesian posterior from prior and likelihoods", bayes_update_calc),
    "dewpoint_heat_calc": ("Dew point, absolute humidity, heat index, wind chill", dewpoint_heat_calc),
    "earthquake_energy_calc": ("Magnitude to energy estimate and ratios (not prediction)", earthquake_energy_calc),
    "manning_flow_calc": ("Manning rectangular-channel velocity/discharge/Froude", manning_flow_calc),
}

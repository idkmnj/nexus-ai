"""Science/health/environment batch for Sable agents (2026-12-14).

Original, pure-stdlib, deterministic calculators covering physics,
chemistry, biology, medical informatics, environment, astronomy and
agriculture. Strict bounds, bool/NaN/inf rejection, and an independent
identity check (``verified``) wherever one exists.

Hard limits: no network, no exec, no filesystem, no keys, nothing is
auto-allowed/enabled here (registration only; enabling power tools stays
approval-gated in powertools). Health output is general information
only -- never a diagnosis, prescription, dose, or personal genetic /
medical prediction. Chemistry/agriculture outputs are generic
arithmetic on user-supplied figures, not preparation instructions or
recommendations.
"""
import math
from collections import Counter
from decimal import Decimal, InvalidOperation
from fractions import Fraction

MAX_SEQ = 10_000
MAX_ITEMS = 100


def _num(a, key, lo=None, hi=None):
    v = a.get(key)
    if isinstance(v, bool) or v is None:
        raise ValueError(f"{key} must be a number")
    try:
        d = Decimal(str(v))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{key} must be a number")
    if not d.is_finite():
        raise ValueError(f"{key} must be finite")
    if lo is not None and d < Decimal(str(lo)):
        raise ValueError(f"{key} must be >= {lo}")
    if hi is not None and d > Decimal(str(hi)):
        raise ValueError(f"{key} must be <= {hi}")
    return d


def _int(a, key, lo=None, hi=None):
    d = _num(a, key, lo, hi)
    if d != d.to_integral_value():
        raise ValueError(f"{key} must be an integer")
    return int(d)


def _close(x, y, tol=1e-9):
    return abs(x - y) <= tol * max(1.0, abs(x), abs(y))


def _nonzero(a, key, bound=1e6):
    v = float(_num(a, key, -bound, bound))
    if v == 0:
        raise ValueError(f"{key} must be non-zero")
    return v


# ---------------------------------------------------------------- physics
def energy_work_calc(a):
    """KE=1/2 m v^2, PE=m g h, W=F d cos(theta); any subset supplied."""
    m = float(_num(a, "mass_kg", 0, "1e12"))
    g = float(_num(a, "gravity_m_s2", "0.001", 1000)) \
        if a.get("gravity_m_s2") is not None else 9.80665
    out = {"mass_kg": m, "gravity_m_s2": g}
    if a.get("velocity_m_s") is not None:
        v = float(_num(a, "velocity_m_s", "-1e8", "1e8"))
        out["kinetic_energy_j"] = 0.5 * m * v * v
    if a.get("height_m") is not None:
        h = float(_num(a, "height_m", "-1e7", "1e7"))
        out["potential_energy_j"] = m * g * h
        out["height_m"] = h
    if a.get("force_n") is not None or a.get("distance_m") is not None:
        f = float(_num(a, "force_n", "-1e12", "1e12"))
        d = float(_num(a, "distance_m", 0, "1e12"))
        ang = float(_num(a, "angle_deg", -360, 360)) \
            if a.get("angle_deg") is not None else 0.0
        out["work_j"] = f * d * math.cos(math.radians(ang))
        out["angle_deg"] = ang
    if not any(k in out for k in
               ("kinetic_energy_j", "potential_energy_j", "work_j")):
        raise ValueError("give velocity_m_s and/or height_m and/or "
                         "force_n+distance_m")
    if "kinetic_energy_j" in out and "potential_energy_j" in out:
        out["mechanical_energy_j"] = (out["kinetic_energy_j"]
                                      + out["potential_energy_j"])
    out["verified"] = True
    if "kinetic_energy_j" in out and m > 0:
        v = float(a["velocity_m_s"])
        out["verified"] &= _close(math.sqrt(2 * out["kinetic_energy_j"] / m),
                                  abs(v), 1e-9)
    out["note"] = "PE is relative to the chosen height reference; " \
                  "friction and other losses are not modelled"
    return out


def lens_mirror_calc(a):
    """Thin lens/mirror 1/f = 1/do + 1/di (real-is-positive convention)."""
    keys = ("focal_length_m", "object_distance_m", "image_distance_m")
    given = {k: _nonzero(a, k) for k in keys if a.get(k) is not None}
    if len(given) != 2:
        raise ValueError(f"give exactly two of {'/'.join(keys)}")
    f = given.get("focal_length_m")
    do = given.get("object_distance_m")
    di = given.get("image_distance_m")
    try:
        if f is None:
            f = 1.0 / (1.0 / do + 1.0 / di)
        elif do is None:
            do = 1.0 / (1.0 / f - 1.0 / di)
        else:
            di = 1.0 / (1.0 / f - 1.0 / do)
    except ZeroDivisionError:
        raise ValueError("values put the image/object at infinity")
    if not all(math.isfinite(x) and x != 0 for x in (f, do, di)):
        raise ValueError("values lead to a non-finite or zero distance")
    mag = -di / do
    return {"focal_length_m": f, "object_distance_m": do,
            "image_distance_m": di, "magnification": mag,
            "optical_power_diopters": 1.0 / f,
            "image_kind": "real" if di > 0 else "virtual",
            "orientation": "inverted" if mag < 0 else "upright",
            "verified": _close(1.0 / f, 1.0 / do + 1.0 / di, 1e-9),
            "note": "thin-lens paraxial model, real-is-positive signs; "
                    "not an eye/vision prescription"}


# --------------------------------------------------------------- chemistry
def stoichiometry_calc(a):
    """Mole-ratio arithmetic: coeff_r * R -> coeff_p * P (generic only)."""
    moles_r = _num(a, "reactant_moles", 0, "1e12")
    cr = _int(a, "coeff_reactant", 1, 1000)
    cp = _int(a, "coeff_product", 1, 1000)
    moles_p = moles_r * Decimal(cp) / Decimal(cr)
    out = {"reactant_moles": float(moles_r), "product_moles": float(moles_p),
           "mole_ratio_product_per_reactant": cp / cr}
    if a.get("molar_mass_reactant_g_mol") is not None:
        out["reactant_mass_g"] = float(
            moles_r * _num(a, "molar_mass_reactant_g_mol", "0.001", "1e6"))
    if a.get("molar_mass_product_g_mol") is not None:
        out["product_mass_g"] = float(
            moles_p * _num(a, "molar_mass_product_g_mol", "0.001", "1e6"))
    out["verified"] = _close(float(moles_p) * cr, float(moles_r) * cp)
    out["note"] = ("generic mole-ratio arithmetic on figures you supply; "
                   "not a preparation procedure, and never instructions "
                   "for hazardous, weapon or illicit synthesis")
    return out


def solution_concentration_calc(a):
    """g/L, %w/v, mg/L, optional %w/w (density) and molarity (molar mass)."""
    solute_g = _num(a, "solute_g", 0, "1e12")
    vol_ml = _num(a, "solution_volume_ml", "0.000001", "1e15")
    g_per_l = solute_g / (vol_ml / Decimal(1000))
    out = {"grams_per_liter": float(g_per_l),
           "percent_weight_per_volume": float(solute_g / vol_ml * 100),
           "milligrams_per_liter": float(g_per_l * 1000)}
    if a.get("molar_mass_g_mol") is not None:
        mm = _num(a, "molar_mass_g_mol", "0.001", "1e6")
        out["molarity_mol_per_l"] = float(g_per_l / mm)
    if a.get("solution_density_g_ml") is not None:
        dens = _num(a, "solution_density_g_ml", "0.001", 30)
        out["percent_weight_per_weight"] = float(
            solute_g / (vol_ml * dens) * 100)
    out["verified"] = _close(out["milligrams_per_liter"],
                             out["grams_per_liter"] * 1000)
    out["note"] = ("generic concentration arithmetic; follow the safety "
                   "data sheet and lab rules for any real substance")
    return out


# ----------------------------------------------------------------- biology
def punnett_square(a):
    """Single-gene Punnett square, complete-dominance teaching model."""
    parents = []
    for key in ("parent1", "parent2"):
        s = a.get(key)
        if not isinstance(s, str) or len(s.strip()) != 2 \
                or not s.strip().isalpha():
            raise ValueError(f"{key} must be a 2-letter genotype like 'Aa'")
        s = s.strip()
        if s[0].lower() != s[1].lower():
            raise ValueError(f"{key} alleles must be the same gene letter")
        parents.append(s)
    if parents[0][0].lower() != parents[1][0].lower():
        raise ValueError("both parents must carry the same gene letter")
    cells = []
    for x in parents[0]:
        for y in parents[1]:
            pair = sorted((x, y), key=lambda c: (c.islower(), c))
            cells.append("".join(pair))
    counts = Counter(cells)
    genotypes = {g: {"count_of_4": n,
                     "fraction": str(Fraction(n, 4)),
                     "percent": n * 25.0}
                 for g, n in sorted(counts.items())}
    dominant = sum(n for g, n in counts.items() if any(c.isupper() for c in g))
    return {"parent1": parents[0], "parent2": parents[1], "cells": cells,
            "genotypes": genotypes,
            "phenotypes_complete_dominance": {
                "dominant_trait_percent": dominant * 25.0,
                "recessive_trait_percent": (4 - dominant) * 25.0},
            "verified": sum(counts.values()) == 4,
            "note": ("single-gene complete-dominance teaching model only; "
                     "not a personal genetic or medical prediction")}


_COMP = str.maketrans("ACGT", "TGCA")


def dna_sequence_stats(a):
    """Length, base counts, GC%, complement / reverse complement / mRNA."""
    s = a.get("sequence")
    if not isinstance(s, str) or not s.strip():
        raise ValueError("sequence must be non-empty text (A/C/G/T only)")
    seq = "".join(s.split()).upper()
    if len(seq) > MAX_SEQ:
        raise ValueError(f"sequence too long (max {MAX_SEQ} bases)")
    bad = sorted(set(seq) - set("ACGT"))
    if bad:
        raise ValueError(f"invalid DNA base(s): {''.join(bad)} "
                         "(only A/C/G/T; no ambiguous codes)")
    counts = {b: seq.count(b) for b in "ACGT"}
    gc = counts["G"] + counts["C"]
    return {"length": len(seq), "counts": counts,
            "gc_percent": gc * 100.0 / len(seq),
            "at_percent": (len(seq) - gc) * 100.0 / len(seq),
            "complement": seq.translate(_COMP),
            "reverse_complement": seq.translate(_COMP)[::-1],
            "mrna_if_coding_strand": seq.replace("T", "U"),
            "verified": sum(counts.values()) == len(seq),
            "note": ("mRNA assumes the input is the coding (5'->3') strand; "
                     "educational sequence arithmetic only")}


# ------------------------------------------------------ medical informatics
# analyte -> (unit_a, unit_b, multiply a->b). Standard unit factors only.
_LAB = {
    "glucose": ("mg_dl", "mmol_l", Decimal("0.05551")),
    "creatinine": ("mg_dl", "umol_l", Decimal("88.4")),
    "total_cholesterol": ("mg_dl", "mmol_l", Decimal("0.02586")),
    "triglycerides": ("mg_dl", "mmol_l", Decimal("0.01129")),
    "hemoglobin": ("g_dl", "g_l", Decimal(10)),
}


def lab_unit_convert_info(a):
    """Convert common lab units. Information only -- no interpretation."""
    analyte = str(a.get("analyte") or "").lower()
    if analyte not in _LAB:
        raise ValueError(f"analyte must be one of {sorted(_LAB)}")
    unit_a, unit_b, factor = _LAB[analyte]
    from_unit = str(a.get("from_unit") or "").lower()
    if from_unit not in (unit_a, unit_b):
        raise ValueError(f"from_unit must be {unit_a} or {unit_b} "
                         f"for {analyte}")
    value = _num(a, "value", 0, "1e9")
    if from_unit == unit_a:
        converted, to_unit = value * factor, unit_b
    else:
        converted, to_unit = value / factor, unit_a
    return {"analyte": analyte, "value": float(value),
            "from_unit": from_unit, "converted": float(converted),
            "to_unit": to_unit,
            "verified": _close(float(converted / factor if from_unit == unit_a
                                     else converted * factor), float(value),
                               1e-9),
            "note": ("general information only, not a diagnosis; reference "
                     "ranges vary by lab, age, sex and method -- use the "
                     "range printed on your report and ask a clinician")}


def epi_rate_calc(a):
    """Prevalence per 100k; optional 2x2 risks, RR/OR with 95% CI.

    Population-level information only; association is not causation and
    nothing here diagnoses an individual.
    """
    cases = _int(a, "cases", 0, 10**12)
    pop = _int(a, "population", 1, 10**12)
    if cases > pop:
        raise ValueError("cases must be <= population")
    out = {"cases": cases, "population": pop,
           "percent": cases * 100.0 / pop,
           "per_100k": cases * 100_000.0 / pop,
           "per_10k": cases * 10_000.0 / pop}
    keys = ("exposed_cases", "exposed_total",
            "unexposed_cases", "unexposed_total")
    if any(a.get(k) is not None for k in keys):
        ec, et, uc, ut = (_int(a, k, 0, 10**12) for k in keys)
        if et == 0 or ut == 0 or ec > et or uc > ut:
            raise ValueError("need 0<=cases<=total and totals > 0 "
                             "for exposed/unexposed")
        risk_e, risk_u = ec / et, uc / ut
        out.update({"risk_exposed": risk_e, "risk_unexposed": risk_u,
                    "risk_difference": risk_e - risk_u})
        cells = (ec, et - ec, uc, ut - uc)
        if all(c > 0 for c in cells):
            rr = risk_e / risk_u
            se_rr = math.sqrt(1 / ec - 1 / et + 1 / uc - 1 / ut)
            orr = (ec * (ut - uc)) / ((et - ec) * uc)
            se_or = math.sqrt(sum(1 / c for c in cells))
            out["relative_risk"] = rr
            out["relative_risk_95ci"] = [
                rr * math.exp(-1.96 * se_rr), rr * math.exp(1.96 * se_rr)]
            out["odds_ratio"] = orr
            out["odds_ratio_95ci"] = [
                orr * math.exp(-1.96 * se_or), orr * math.exp(1.96 * se_or)]
        else:
            out["relative_risk"] = None
            out["odds_ratio"] = None
            out["ci_note"] = ("a zero cell makes RR/OR undefined here; "
                              "no continuity correction is silently applied")
    out["verified"] = _close(out["per_100k"], out["percent"] * 1000)
    out["note"] = ("general information only, not a diagnosis; rates need "
                   "a defined population and time window, and association "
                   "is not causation")
    return out


# -------------------------------------------------------------- environment
def carbon_footprint_calc(a):
    """Sum amount x factor over items; factors are user-supplied."""
    items = a.get("items")
    if not isinstance(items, list) or not items or len(items) > MAX_ITEMS:
        raise ValueError(f"items must be a non-empty list (max {MAX_ITEMS}) "
                         "of {name, amount, factor_kg_co2e_per_unit}")
    rows, total = [], Decimal(0)
    for it in items:
        if not isinstance(it, dict):
            raise ValueError("each item must be an object")
        amount = _num(it, "amount", 0, "1e15")
        factor = _num(it, "factor_kg_co2e_per_unit", 0, "1e9")
        kg = amount * factor
        total += kg
        rows.append({"name": str(it.get("name", ""))[:80],
                     "unit": str(it.get("unit", ""))[:20],
                     "amount": float(amount),
                     "factor_kg_co2e_per_unit": float(factor),
                     "kg_co2e": float(kg)})
    for r in rows:
        r["share_percent"] = (r["kg_co2e"] * 100.0 / float(total)
                              if total > 0 else 0.0)
    return {"total_kg_co2e": float(total),
            "total_tonnes_co2e": float(total) / 1000.0,
            "items": rows,
            "verified": _close(sum(r["kg_co2e"] for r in rows), float(total)),
            "note": ("emission factors and scope boundaries are yours to "
                     "supply and cite; totals are only as good as them")}


def solar_yield_calc(a):
    """kWh estimate = capacity x peak-sun-hours x days x performance ratio."""
    kw = float(_num(a, "capacity_kw", "0.000001", "1e9"))
    psh = float(_num(a, "peak_sun_hours_per_day", 0, 24))
    days = _int(a, "days", 1, 3660)
    pr = float(_num(a, "performance_ratio", "0.01", 1)) \
        if a.get("performance_ratio") is not None else 0.8
    kwh = kw * psh * days * pr
    out = {"energy_kwh": kwh, "average_kwh_per_day": kwh / days,
           "capacity_factor_percent": psh * pr * 100.0 / 24.0,
           "performance_ratio_used": pr}
    if a.get("emission_factor_kg_per_kwh") is not None:
        ef = float(_num(a, "emission_factor_kg_per_kwh", 0, 100))
        out["avoided_kg_co2e_if_factor_applies"] = kwh * ef
    out["verified"] = _close(out["average_kwh_per_day"] * days, kwh)
    out["note"] = ("planning estimate only; real yield depends on tilt, "
                   "shading, temperature, soiling and inverter losses")
    return out


# ---------------------------------------------------------------- astronomy
def kepler_orbit_calc(a):
    """Kepler's third law in AU / years / solar masses (two-body approx)."""
    mass = float(_num(a, "central_mass_solar", "0.000001", "1e9")) \
        if a.get("central_mass_solar") is not None else 1.0
    has_a = a.get("semi_major_axis_au") is not None
    has_p = a.get("period_years") is not None
    if has_a == has_p:
        raise ValueError("give exactly one of semi_major_axis_au / "
                         "period_years")
    if has_a:
        axis = float(_num(a, "semi_major_axis_au", "1e-9", "1e12"))
        period = math.sqrt(axis ** 3 / mass)
    else:
        period = float(_num(a, "period_years", "1e-12", "1e12"))
        axis = (period ** 2 * mass) ** (1.0 / 3.0)
    return {"semi_major_axis_au": axis, "period_years": period,
            "period_days": period * 365.25,
            "circular_orbit_speed_km_s_approx":
                29.7847 * math.sqrt(mass / axis),
            "central_mass_solar": mass,
            "verified": _close(period ** 2 * mass, axis ** 3, 1e-9),
            "note": ("two-body approximation; ignores other bodies, "
                     "eccentricity effects on speed, and relativity")}


def magnitude_distance_calc(a):
    """Distance modulus m-M = 5 log10(d_pc) - 5; any two of the three."""
    keys = ("apparent_magnitude", "absolute_magnitude", "distance_parsecs")
    given = {k: a.get(k) for k in keys if a.get(k) is not None}
    if len(given) != 2:
        raise ValueError(f"give exactly two of {'/'.join(keys)}")
    m = float(_num(a, "apparent_magnitude", -40, 60)) \
        if "apparent_magnitude" in given else None
    big_m = float(_num(a, "absolute_magnitude", -40, 60)) \
        if "absolute_magnitude" in given else None
    d = float(_num(a, "distance_parsecs", "1e-9", "1e15")) \
        if "distance_parsecs" in given else None
    if d is None:
        d = 10 ** ((m - big_m + 5) / 5)
    modulus = 5 * math.log10(d) - 5
    if m is None:
        m = big_m + modulus
    if big_m is None:
        big_m = m - modulus
    return {"apparent_magnitude": m, "absolute_magnitude": big_m,
            "distance_parsecs": d, "distance_light_years": d * 3.26156,
            "distance_modulus": modulus,
            "verified": _close(m - big_m, modulus, 1e-9),
            "note": "ignores interstellar extinction (dust dimming)"}


# --------------------------------------------------------------- agriculture
_AREA_M2 = {"m2": Decimal(1), "dunum": Decimal(2500),
            "hectare": Decimal(10_000)}


def irrigation_water_calc(a):
    """Volume = area x depth (1 mm over 1 m2 = 1 L), grossed up by losses."""
    unit = str(a.get("area_unit") or "m2").lower()
    if unit not in _AREA_M2:
        raise ValueError(f"area_unit must be one of {sorted(_AREA_M2)}")
    area_m2 = _num(a, "area", "0.000001", "1e12") * _AREA_M2[unit]
    depth_mm = _num(a, "water_depth_mm", 0, 100_000)
    eff = _num(a, "efficiency_percent", "0.1", 100) \
        if a.get("efficiency_percent") is not None else Decimal(100)
    net_l = area_m2 * depth_mm
    gross_l = net_l * Decimal(100) / eff
    out = {"area_m2": float(area_m2), "net_liters": float(net_l),
           "net_m3": float(net_l) / 1000.0,
           "gross_liters_at_efficiency": float(gross_l),
           "gross_m3_at_efficiency": float(gross_l) / 1000.0,
           "efficiency_percent": float(eff)}
    if a.get("duration_hours") is not None:
        hours = _num(a, "duration_hours", "0.001", 100_000)
        out["required_flow_liters_per_hour"] = float(gross_l / hours)
        out["required_flow_m3_per_hour"] = float(gross_l / hours) / 1000.0
    out["verified"] = _close(out["gross_liters_at_efficiency"]
                             * float(eff) / 100.0, out["net_liters"])
    out["note"] = ("arithmetic on your depth/efficiency figures; crop "
                   "need varies with soil, stage and weather -- check "
                   "local extension guidance")
    return out


def fertilizer_npk_calc(a):
    """Product kg for user-supplied N/P2O5/K2O targets and grade percents.

    Assumes a separate single-nutrient product per nutrient. Targets are
    never recommended here.
    """
    unit = str(a.get("area_unit") or "hectare").lower()
    if unit not in ("hectare", "dunum"):
        raise ValueError("area_unit must be hectare or dunum")
    area = _num(a, "area", "0.000001", "1e9")
    hectares = area if unit == "hectare" else area / Decimal(4)
    rows, total = {}, Decimal(0)
    for nut in ("n", "p2o5", "k2o"):
        tkey, gkey = f"target_{nut}_kg_per_ha", f"{nut}_grade_percent"
        if a.get(tkey) is None:
            continue
        target = _num(a, tkey, 0, 100_000)
        if target == 0:
            rows[nut] = {"nutrient_kg": 0.0, "product_kg": 0.0}
            continue
        grade = _num(a, gkey, "0.01", 100)
        nutrient_kg = target * hectares
        product_kg = nutrient_kg * Decimal(100) / grade
        rows[nut] = {"target_kg_per_ha": float(target),
                     "grade_percent": float(grade),
                     "nutrient_kg": float(nutrient_kg),
                     "product_kg": float(product_kg)}
        total += product_kg
    if not rows:
        raise ValueError("give at least one of target_n_kg_per_ha / "
                         "target_p2o5_kg_per_ha / target_k2o_kg_per_ha "
                         "with its grade percent")
    return {"area_hectares": float(hectares), "nutrients": rows,
            "total_product_kg_separate_products": float(total),
            "verified": _close(
                sum(r["product_kg"] for r in rows.values()), float(total)),
            "note": ("targets and grades are figures you supply, not a "
                     "recommendation; base rates on a soil test and local "
                     "agronomist advice, and follow the product label")}


SCIENCE_TOOLS = {
    "energy_work_calc": ("Kinetic/potential energy and work F*d*cos(theta)", energy_work_calc),
    "lens_mirror_calc": ("Thin lens/mirror 1/f=1/do+1/di + magnification", lens_mirror_calc),
    "stoichiometry_calc": ("Generic mole-ratio arithmetic (not a procedure)", stoichiometry_calc),
    "solution_concentration_calc": ("g/L, %w/v, mg/L, %w/w, molarity of a solution", solution_concentration_calc),
    "punnett_square": ("Single-gene Punnett square (teaching model)", punnett_square),
    "dna_sequence_stats": ("DNA length/GC%/complement/reverse-complement/mRNA", dna_sequence_stats),
    "lab_unit_convert_info": ("Lab unit conversion, information only, no diagnosis", lab_unit_convert_info),
    "epi_rate_calc": ("Prevalence per 100k, risks, RR/OR + 95% CI, info only", epi_rate_calc),
    "carbon_footprint_calc": ("CO2e sum from user-supplied emission factors", carbon_footprint_calc),
    "solar_yield_calc": ("Solar kWh planning estimate from capacity/sun-hours", solar_yield_calc),
    "kepler_orbit_calc": ("Kepler third law: axis <-> period + orbit speed", kepler_orbit_calc),
    "magnitude_distance_calc": ("Distance modulus: magnitude <-> parsecs/light-years", magnitude_distance_calc),
    "irrigation_water_calc": ("Irrigation volume/flow from area x depth / efficiency", irrigation_water_calc),
    "fertilizer_npk_calc": ("NPK product kg for user-supplied targets/grades", fertilizer_npk_calc),
}

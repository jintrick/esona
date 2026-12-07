"""所定疾患施設療養費の式と拒否条件を独立した入力で確かめる。"""
from __future__ import annotations

import datetime as dt

from app.doctype import FORM_DEFINITIONS
from app.doctype.specified_disease import specified_disease


def _error_fields(errors):
    return {key for error in errors for key in error.fields}


def test_medicine_periods_include_both_ends_and_use_each_rows_delay():
    values = {
        "diagnosis_date": "2024-03-10",
        "treatment_from": "2024-03-10",
        "treatment_to": "2024-03-12",
        "drug_1_delay": 1,
        "drug_2_delay": 3,
    }

    result = specified_disease.calculate(values, today=dt.date(2024, 3, 12))

    assert result["drug_1_days"] == 3
    assert result["drug_1_period"] == "2024/3/11 ～ 2024/3/13"
    assert result["drug_2_days"] == 3
    assert result["drug_2_period"] == "2024/3/13 ～ 2024/3/15"
    assert result["report_month"] == "令和6年3月分"


def test_infusion_period_uses_its_own_duration_or_treatment_end_when_zero():
    values = {
        "treatment_from": "2024-04-30",
        "treatment_to": "2024-05-02",
        "lactec_delay": 1,
        "lactec_days": 2,
        "unasyn_delay": 0,
        "unasyn_days": 0,
    }

    result = specified_disease.calculate(values)

    assert result["lactec_period"] == "2024/5/1 ～ 2024/5/2"
    assert result["unasyn_period"] == "2024/4/30 ～ 2024/5/2"


def test_invalid_order_and_nonfinite_or_fractional_day_inputs_are_rejected():
    errors = specified_disease.validate({
        "treatment_from": "2024-05-02",
        "treatment_to": "2024-05-01",
        "drug_1_delay": float("nan"),
        "lactec_d_days": 1.5,
        "nebulizer_days": -1,
    })

    assert {"treatment_to", "drug_1_delay", "lactec_d_days", "nebulizer_days"} <= _error_fields(errors)


def test_date_overflow_from_a_finite_delay_or_duration_is_rejected():
    errors = specified_disease.validate({
        "treatment_from": "9999-12-30",
        "treatment_to": "9999-12-31",
        "drug_2_delay": 1,
        "lactec_days": 3,
    })

    assert {"drug_2_delay", "lactec_days"} <= _error_fields(errors)


def test_new_record_does_not_restore_date_fields_from_previous_values():
    values = {"diagnosis_date": "2024-01-02", "treatment_from": "2024-01-02"}

    specified_disease.initialize(values, today=dt.date(2024, 1, 3))

    assert values == {
        "diagnosis_date": "2024-01-02",
        "treatment_from": "2024-01-02",
        "treatment_to": "2024-01-03",
    }


# --- 病名に合わせた薬剤の目安と算定要件（#6） ---


def test_disease_drug_table_only_uses_names_offered_by_the_form():
    """目安の薬剤が、入力欄の選択肢に無いと警告が出せない。表と選択肢が食い違わないことを確かめる。"""
    form = FORM_DEFINITIONS["specified_disease"]
    offered = set(form.schema.all_fields["drug_1"].options)
    used = {drug for drugs in specified_disease.DISEASE_DRUGS.values() for drug in drugs}
    assert used <= offered


def test_heart_failure_does_not_allow_drugs_and_needs_infusion_or_oxygen():
    base = {"disease_name": "慢性心不全の増悪", "treatment_from": "2024-05-01", "treatment_to": "2024-05-03"}

    assert "drug_2" in _error_fields(specified_disease.requirement_errors(
        {**base, "drug_2": "バクトラミン配合錠", "oxygen_used": True},
    ))
    assert "disease_name" in _error_fields(specified_disease.requirement_errors(
        {**base, "nebulizer_used": True, "other_procedure_used": True},
    ))
    for key in ("lactec_d_used", "lactec_used", "ceftriaxone_used", "unasyn_used", "other_infusion_used", "oxygen_used"):
        assert not specified_disease.requirement_errors({**base, key: True}), key


def test_pneumonia_and_urinary_infection_need_some_test_other_diseases_do_not():
    base = {"treatment_from": "2024-05-01", "treatment_to": "2024-05-03"}
    for disease in ("肺炎", "尿路感染症"):
        assert "urine_test" in _error_fields(specified_disease.requirement_errors(
            {**base, "disease_name": disease},
        ))
        for key in ("urine_test", "blood_test", "other_test"):
            assert not specified_disease.requirement_errors(
                {**base, "disease_name": disease, key: True},
            ), (disease, key)
    for disease in ("帯状疱疹", "蜂窩織炎", "慢性心不全の増悪"):
        assert "urine_test" not in _error_fields(specified_disease.requirement_errors(
            {**base, "disease_name": disease, "oxygen_used": True},
        ))


def test_treatment_is_limited_to_seven_days_inclusive():
    base = {"disease_name": "帯状疱疹", "treatment_from": "2024-05-01"}
    assert not specified_disease.requirement_errors({**base, "treatment_to": "2024-05-07"})
    assert "treatment_to" in _error_fields(specified_disease.requirement_errors(
        {**base, "treatment_to": "2024-05-08"},
    ))


def test_validate_reports_requirement_errors_with_the_number_checks():
    errors = specified_disease.validate({
        "disease_name": "肺炎",
        "treatment_from": "2024-05-01",
        "treatment_to": "2024-05-08",
        "drug_1_delay": -1,
    })
    assert {"drug_1_delay", "urine_test", "treatment_to"} <= _error_fields(errors)

from subscription_cash import calculate_cash


def test_cash_plan_includes_bridge_loan_repayment_and_cumulative_need():
    plan = calculate_cash(
        payments=[{"date": "2027-01-01", "amount_won": 50_000_000},
                  {"date": "2027-06-01", "amount_won": 300_000_000},
                  {"date": "2028-01-01", "amount_won": 150_000_000}],
        loan_executions=[{"date": "2027-06-01", "amount_won": 200_000_000},
                         {"date": "2028-01-01", "amount_won": 250_000_000}],
        existing_loan_repayments=[{"date": "2028-01-01", "amount_won": 200_000_000}],
    )

    assert [row["additional_cash_won"] for row in plan["schedule"]] == [50_000_000, 100_000_000, 100_000_000]
    assert plan["cumulative_cash_won"] == 250_000_000


def test_missing_payment_data_is_not_treated_as_zero():
    plan = calculate_cash(payments=[], loan_executions=[], existing_loan_repayments=[])

    assert plan["status"] == "needs_source"
    assert plan["schedule"] == []


def test_negative_or_fractional_won_amount_is_not_calculated():
    from subscription_cash import calculate_cash
    for value in (-1, 1.5, True):
        assert calculate_cash([{'date':'2027-01-01','amount_won':value}],[],[])['status']=='needs_source'


def test_cash_window_reports_range_without_assigning_a_single_payment_day():
    plan=calculate_cash([{'date':None,'due_from':'2027-01-14','due_to':'2027-02-16',
                          'amount_won':100_000_000}],[],[])
    assert plan['status']=='range'
    assert plan['schedule']==[]
    assert plan['known_total_won']==100_000_000
    assert plan['due_windows']==[{'from':'2027-01-14','to':'2027-02-16','amount_won':100_000_000}]

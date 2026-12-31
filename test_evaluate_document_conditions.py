import importlib.util


def test_empty_or_all_held_evaluation_cannot_pass_release():
    assert importlib.util.find_spec('evaluate_document_conditions')
    from evaluate_document_conditions import evaluate_records
    assert not evaluate_records([])['release_ready']
    result=evaluate_records([{'supported_type':'청약','status':'held','facts':[]}])
    assert not result['release_ready']
    assert result['held_rate']==1

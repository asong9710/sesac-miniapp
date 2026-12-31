"""공고가 정한 별도 차량 한도의 산정 단위를 질문 입력에 유지한다."""
import re


def validate_vehicle_scope(contract, documents):
    """여러 대 중 최고액이 기준인 공고에서 차량 합계 입력을 막는다.

    자산 합산 규칙과 별도 차량 한도는 다를 수 있으므로, 원문에 둘 다
    명시된 경우에만 별도 한도의 질문을 검사한다.
    """
    source_has_max = False
    for doc in documents:
        for page in doc.get('pages', []):
            text = re.sub(r'\s+', '', page.get('text', ''))
            if (re.search(r'2대이상.{0,100}자동차', text)
                    and re.search(r'각각의자동차가액중높은(?:차량가액)?을기준', text)):
                source_has_max = True
                break
        if source_has_max:
            break
    if not source_has_max:
        return []

    questions = {q.get('id'): q for q in contract.get('questions', [])}
    vehicle_qids = {
        node.get('question') for node in contract.get('calculations', [])
        if node.get('op') in ('input', 'lookup')
        and node.get('question') in questions
        and re.search(r'자동차|차량', questions[node.get('question')].get('label', ''))
    }
    # Also include numeric vehicle inputs wired directly into conditions.
    for condition in contract.get('conditions', []):
        qid = condition.get('question')
        if (qid in questions and re.search(r'자동차|차량', questions[qid].get('label', ''))
                and not re.search(r'총자산|자산가액', questions[qid].get('label', ''))):
            vehicle_qids.add(qid)

    issues = []
    for qid in vehicle_qids:
        q = questions[qid]
        text = re.sub(r'\s+', '', q.get('label', '') + ' ' + q.get('reason', ''))
        if re.search(r'합계|합산|모든.*(?:가액|금액)|전체.*(?:가액|금액)', text):
            issues.append(f"{qid}: 별도 자동차 한도 입력을 합계로 묻고 있습니다. 원문은 여러 대 보유 시 가장 높은 차량가액을 기준으로 합니다.")
            continue
        if not re.search(r'높은|최고|가장큰|큰금액|최댓값', text):
            issues.append(f"{qid}: 여러 대 보유 시 원문의 최고 차량가액 기준이 입력 정의에 연결되지 않았습니다.")
    return issues

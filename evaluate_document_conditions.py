"""원문 정답과 실제 처리 기록을 대조한다. 표본 부족·전량 보류는 출시 통과가 아니다."""
import argparse
import json
import re
from pathlib import Path
from hashlib import sha256


def verify_evidence(fact):
    from io import BytesIO
    from pypdf import PdfReader
    digest=fact.get('document_sha256','')
    if not re.fullmatch(r'[0-9a-f]{64}',digest):
        return False
    path=Path(__file__).parent/'data'/'notice_sources'/(digest+'.pdf')
    try:
        data=path.read_bytes()
        if sha256(data).hexdigest()!=digest:
            return False
        page=int(fact['pdf_page'])
        text=PdfReader(BytesIO(data)).pages[page-1].extract_text() or ''
        quote=fact.get('quote') or ''
        return page>0 and bool(quote) and quote in text
    except (OSError,ValueError,KeyError,IndexError):
        return False


def evaluate_records(records):
    public=[r for r in records if r.get('status')=='published']
    facts=[f for r in public for f in r.get('facts',[])]
    wrong=sum(f.get('actual')!=f.get('expected') for f in facts)
    linked=sum(verify_evidence(f) for f in facts)
    missing=sum(len(r.get('missing_fields',[])) for r in records)
    types={r.get('supported_type') for r in records}
    completed={r.get('supported_type') for r in public if r.get('facts')}
    cash_errors=sum(r.get('cash_error_won',0)!=0 for r in public)
    stale=sum(bool(r.get('stale_publication')) for r in records)
    held=sum(r.get('status')!='published' for r in records)
    ready=bool(records and facts) and wrong==0 and linked==len(facts) and not cash_errors and not stale and types<=completed
    return {'release_ready':ready,'records':len(records),'published':len(public),'wrong_approvals':wrong,
            'evidence_link_rate':linked/len(facts) if facts else 0,'cash_errors':cash_errors,
            'stale_publications':stale,'missing_fields':missing,'held_rate':held/len(records) if records else None,
            'types_without_completion':sorted(str(t) for t in types-completed)}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--manifest',type=Path,required=True)
    parser.add_argument('--results',type=Path)
    parser.add_argument('--output',type=Path,default=Path('docs/document-conditions-evaluation.json'))
    args=parser.parse_args()
    manifest=json.loads(args.manifest.read_text())
    documents=manifest.get('documents',[])
    source_checks=[]
    for row in documents:
        path=Path(row['path'])
        if not path.exists():
            path=args.manifest.parent / row['path']
        exists=path.exists()
        source_checks.append({'path':row['path'],'exists':exists,'hash_matches':exists and sha256(path.read_bytes()).hexdigest()==row['sha256']})
    records=json.loads(args.results.read_text()) if args.results else []
    report=evaluate_records(records)
    report['source_checks']=source_checks
    report['release_ready']=report['release_ready'] and all(r['hash_matches'] for r in source_checks)
    report['limitations']=[] if args.results else ['원문 대조 정답과 승인 결과가 제공되지 않아 출시 판정 보류']
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps(report,ensure_ascii=False,indent=2))
    return 0 if report['release_ready'] else 2


if __name__=='__main__':
    raise SystemExit(main())

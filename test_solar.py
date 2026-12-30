import solar


def test_chat_limits_connection_and_response_wait(monkeypatch):
    captured={}
    class Response:
        def raise_for_status(self):
            pass
        def json(self):
            return {'choices':[]}
    def post(url,**kwargs):
        captured.update(url=url,**kwargs)
        return Response()
    monkeypatch.setenv('UPSTAGE_API_KEY','test-only')
    monkeypatch.setattr(solar.requests,'post',post)

    assert solar.chat([{'role':'user','content':'test'}])=={'choices':[]}
    assert captured['timeout']==(5,90)

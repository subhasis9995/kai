from kai.__main__ import main


def test_doctor_mock_exit0(capsys):
    assert main(["doctor", "--mock"]) == 0
    assert "claude-cli" in capsys.readouterr().out

def test_doctor_fail_nonzero(monkeypatch, capsys):
    from kai import probes
    monkeypatch.setattr("kai.__main__.run_all",
                        lambda cfg, mock=False: [probes.Result("x", "fail", "boom")])
    assert main(["doctor"]) == 1
    assert "boom" in capsys.readouterr().out

def test_skip_is_not_failure(monkeypatch):
    from kai import probes
    monkeypatch.setattr("kai.__main__.run_all",
                        lambda cfg, mock=False: [probes.Result("g", "skip", "")])
    assert main(["doctor"]) == 0

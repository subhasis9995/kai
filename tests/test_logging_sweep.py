import logging

from kai import downloads, model_test, orchestrator


def test_modules_define_a_logger_for_their_failure_paths():
    for m in (downloads, model_test, orchestrator):
        assert isinstance(m.log, logging.Logger) and m.log.name == "kai." + m.__name__.split(".")[-1]

from core import ContentType, Message
import main as push_main


class FakeSource:
    def __init__(self, **kwargs):
        pass

    def run(self):
        return Message(title='test', content='test', type=ContentType.TEXT)


class FakeEngine:
    def register_source(self, name, source):
        pass

    def run_with_message(self, message, source_name, channel_names=None):
        return False


class FakeScheduler:
    def __init__(self):
        self.failures = []

    def plan_day(self):
        pass

    def should_run_today(self, module):
        return True

    def record_start(self, module):
        pass

    def record_failure(self, module, detail):
        self.failures.append((module, detail))


def test_pushplus_rejection_is_a_failed_run(monkeypatch):
    scheduler = FakeScheduler()
    monkeypatch.setitem(push_main.MODULES, 'delivery_test', {'class': FakeSource})
    monkeypatch.setattr(push_main, 'get_engine', lambda *args, **kwargs: FakeEngine())
    monkeypatch.setattr(push_main, 'get_scheduler', lambda: scheduler)

    assert push_main.run_modules(['delivery_test'], force=True) is False
    assert scheduler.failures
    assert '0/1' in scheduler.failures[0][1]


def test_cli_uses_source_page_delivery_and_reports_partial_failure(monkeypatch):
    calls = []

    class PageSource(FakeSource):
        def run(self):
            return [Message(title='first', content='a'), Message(title='second', content='b')]

        def deliver_messages(self, engine, name, messages):
            calls.append((name, len(messages)))
            return 1

    scheduler = FakeScheduler()
    monkeypatch.setitem(push_main.MODULES, 'paper_delivery_test', {'class': PageSource})
    monkeypatch.setattr(push_main, 'get_engine', lambda *args, **kwargs: FakeEngine())
    monkeypatch.setattr(push_main, 'get_scheduler', lambda: scheduler)
    assert push_main.run_modules(['paper_delivery_test'], force=True) is False
    assert calls == [('paper_delivery_test', 2)]
    assert '1/2' in scheduler.failures[0][1]

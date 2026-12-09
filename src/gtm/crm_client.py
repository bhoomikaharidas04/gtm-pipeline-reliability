import random
from gtm.retry import TransientError
class FakeCRM:
    '''Stands in for a real CRM. Fails randomly so recovery can be tested.'''
    def __init__(self, failure_rate: float = 0.3, seed: int | None = None):
        self.records: dict[str, dict] = {}
        self.failure_rate = failure_rate
        self.rng = random.Random(seed)
        self.calls = 0
    def upsert(self, account: dict) -> str:
        self.calls += 1
        if self.rng.random() < self.failure_rate:
            raise TransientError('429 Too Many Requests', retry_after=0.1)
        key = account['account_key']
        action = 'updated' if key in self.records else 'created'
        self.records[key] = {'domain': account['domain'], 'score': 
account['score']}
        return action
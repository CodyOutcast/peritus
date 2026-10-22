"""Balanced raw-asset postings for a simulated book; no external side effects."""
from collections import Counter


class Ledger:
    def __init__(self):
        self.balances = Counter()
        self.sequence = 0

    def post(self, at, reason, transfers, emit, **details):
        """Atomically transfer integer asset units, retaining both posting legs.

        External and expense accounts are accounting counterparts. Wallet,
        inventory and locked-rent accounts can never borrow or go negative.
        """
        changes = Counter()
        postings = []
        for asset, source, destination, amount in transfers:
            if type(amount) is not int or amount < 0 or source == destination:
                raise ValueError('Invalid ledger transfer')
            if not amount:
                continue
            changes[(asset, source)] -= amount
            changes[(asset, destination)] += amount
            postings.extend([{'asset': asset, 'account': source, 'units': str(-amount)},
                             {'asset': asset, 'account': destination, 'units': str(amount)}])
        for (asset, account), delta in changes.items():
            if account.startswith(('wallet:', 'inventory:', 'rent:')) and self.balances[(asset, account)] + delta < 0:
                raise ValueError('Simulated asset overdraft')
        for key, delta in changes.items():
            self.balances[key] += delta
        self.sequence += 1
        emit({'type': 'journal', 'sequence': self.sequence, 'at': at.isoformat(),
              'reason': reason, 'postings': postings, **details})

    def balance(self, asset, account):
        return self.balances[(asset, account)]

    def snapshot(self):
        return [{'asset': asset, 'account': account, 'units': str(amount)}
                for (asset, account), amount in sorted(self.balances.items()) if amount]

"""Background checks for Arena data, separate from the software updater."""
from collections import defaultdict
from queue import Empty, SimpleQueue
from threading import Thread
from time import monotonic


REFRESH_SECONDS = 6 * 3600


class RefreshTimer:
    """Only the Tk thread calls tick(). A worker never touches widgets or game state."""

    def __init__(self, fetch, apply, *, busy=lambda: False, clock=monotonic):
        self.fetch, self.apply, self.busy, self.clock = fetch, apply, busy, clock
        self.results = SimpleQueue()
        self.due = clock()
        self.running = False

    def _run(self):
        try:
            result = self.fetch()
        except Exception:
            import logging
            logging.getLogger(__name__).exception('Could not refresh Arena statistics')
            result = None
        self.results.put(result)

    def tick(self):
        if self.busy():
            return
        if self.running:
            try:
                result = self.results.get_nowait()
            except Empty:
                return
            self.running = False
            self.apply(result)
            return
        now = self.clock()
        if now >= self.due:
            self.due = now + REFRESH_SECONDS
            self.running = True
            Thread(target=self._run, name="arena-statistics", daemon=True).start()


def personal_totals(runs):
    """Observed results from local completed runs. Never export or merge with global statistics."""
    samples = defaultdict(list)
    for run in runs:
        name, wins, losses = run.get('class_name'), run.get('wins'), run.get('losses')
        if (not name or run.get('mode') != 'underground' or run.get('status') != 'completed'
                or str(run.get('run_id', '')).startswith('unlinked:') or run.get('unknown_results')
                or type(wins) is not int or type(losses) is not int
                or not ((wins == 12 and 0 <= losses < 3) or (losses == 3 and 0 <= wins < 12))
                or run.get('match_count') != wins + losses + (run.get('ties') or 0)):
            continue
        samples[name].append(wins)
    return {name: {'runs': len(rows), 'average_wins': sum(rows) / len(rows),
                   'twelve_win_rate': rows.count(12) / len(rows)} for name, rows in samples.items()}


def start_background(panel, fetch, *, busy=lambda: False, on_change=None):
    """Apply each snapshot in the UI loop. Never replace a newer manual result."""
    original = [None]

    def deliver(data):
        if panel.snapshot is not original[0]:
            return
        if data is None:
            data = dict(panel.snapshot)
            data['metadata'] = dict(data['metadata'], stats_refresh_failed=[
                'hsreplay', 'heartharena', 'hsreplay_hero', 'hsreplay_legendary', 'pool'],
                refresh_errors=['连接失败，保留上次统计'])
        panel.set_snapshot(data)
        if on_change:
            on_change(data)

    timer = RefreshTimer(fetch, deliver, busy=lambda: panel.active_job or busy())

    def poll():
        try:
            if not timer.running and timer.clock() >= timer.due:
                original[0] = panel.snapshot
            timer.tick()
            if not timer.running:
                original[0] = None
        finally:
            panel.root.after(1000 if timer.running or timer.clock() >= timer.due else 15000, poll)

    panel.root.after(900, poll)
    return timer

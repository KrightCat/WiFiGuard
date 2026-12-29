import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from engine import Engine
from demo_fixture import TEST_CONFIG as DEFAULTS
from policy import ModeControl
from scout import CandidateCache
from test_engine import FakeNative, FakeProbe, FastStop
from test_fixed import StubScout


class ManualRecoveryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.native = FakeNative(self.root)
        self.stop = FastStop()
        self.control = ModeControl('fast', ['Lab-415-AP'])
        self.config = dict(DEFAULTS, scan_wait_seconds=0.001)
        self.native.items[0].state, self.native.items[0].ipv4 = 4, ''

    def run_engine(self, finish, probe=None):
        events=[]
        def emit(k,v):
            events.append((k,v))
            if finish(k,v): self.stop.set()
        engine=Engine(self.root,self.config,self.stop,emit,self.control)
        engine.probe=probe or FakeProbe(True)
        engine.quality=None; engine.scout_factory=StubScout
        with patch('controller.is_admin',return_value=True): engine.monitor(self.native)
        return events

    def test_disconnected_recovers_without_prompt_or_download(self):
        events=self.run_engine(lambda k,v:k=='log' and 'WLAN 2 已连接 Lab-415-AP' in v)
        self.assertIn(('connect','a','Lab-415-AP'),self.native.operations)
        self.assertFalse(any(k=='proposal' for k,v in events))
        self.assertEqual(self.native.metrics,self.native.original)

    def test_no_dhcp_recovers(self):
        self.native.items[0].state=1
        self.test_disconnected_recovers_without_prompt_or_download()

    def test_candidate_failing_internet_check_never_used_on_primary(self):
        probe=FakeProbe(); probe.check=lambda *args: type('Result',(),{'ok':False})()
        self.run_engine(lambda k,v:k=='status' and '暂无验证可用' in v,probe)
        self.assertFalse(any(op[0]=='connect' and op[1]=='a' for op in self.native.operations))

    def test_healthy_primary_still_needs_manual_approval(self):
        self.native.items[0].state,self.native.items[0].ipv4=1,'192.168.1.2'
        self.run_engine(lambda k,v:k=='status' and '联网正常' in v)
        self.assertFalse(any(op[0]=='connect' for op in self.native.operations))

    def test_user_connects_primary_during_scout_probe_not_overridden(self):
        probe=FakeProbe(True)
        original=probe.check
        def check(a,stop):
            if a.guid=='b':
                self.native.items[0].state,self.native.items[0].ipv4=1,'192.168.1.2'
            return original(a,stop)
        probe.check=check
        self.run_engine(lambda k,v:k=='status' and '暂无验证可用' in v,probe)
        self.assertFalse(any(op[0]=='connect' and op[1]=='a' for op in self.native.operations))

    def test_selection_change_cancels_recovery(self):
        self.native.on_connect=lambda:self.control.configure('fast',['Lab-422-AP'])
        engine=Engine(self.root,self.config,self.stop,lambda *args:None,self.control)
        engine.probe=FakeProbe(True)
        self.control.set_recovering(True)
        self.assertFalse(engine.recover_manual(self.native,*self.native.adapters(),CandidateCache(300),Mock()))
        self.assertFalse(any(op[0]=='connect' and op[1]=='a' for op in self.native.operations))

    def test_hotspot_blocks_recovery(self):
        a=self.native.items[1]; a.state,a.ssid=1,'Demo-Phone'
        self.run_engine(lambda k,v:k=='status' and '热点保护中' in v)
        self.assertFalse(any(op[0]=='connect' for op in self.native.operations))

    def test_unselected_networks_are_not_used(self):
        self.control.configure('fast',['Lab-998-AP'])
        self.run_engine(lambda k,v:k=='status' and '暂无验证可用' in v)
        self.assertFalse(any(op[0]=='connect' for op in self.native.operations))

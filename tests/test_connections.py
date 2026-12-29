import unittest
from winwifi import Native

class Connections(unittest.TestCase):
    def fake(self, row):
        native=Native.__new__(Native)
        native.handle=None
        native.visible_networks=lambda guid:[dict(ssid='Home<&',signal=70,connectable=True,**row)]
        native.calls=[]
        native.modes=[]
        native.set_profile=lambda *args: native.calls.append(('profile',args[3])) or 0
        def connect(*args):
            native.modes.append(args[2]._obj.mode)
            native.calls.append(('connect',args[2]._obj.profile))
            return 0
        native.connect_api=connect
        return native

    def test_saved_encrypted_profile_connects_without_open_profile(self):
        n=self.fake(dict(open=False,profile='saved-home',auth=7,cipher=4))
        n.connect_open('00000000-0000-0000-0000-000000000001','Home<&')
        self.assertEqual(n.calls,[('connect','saved-home')])

    def test_password_xml_escaped_and_manual(self):
        n=self.fake(dict(open=False,profile='',auth=7,cipher=4))
        n.connect_open('00000000-0000-0000-0000-000000000001','Home<&','abc<&1234')
        xml=n.calls[0][1]
        self.assertIn('abc&lt;&amp;1234',xml)
        self.assertIn('<connectionMode>manual</connectionMode>',xml)
        self.assertIn('<authentication>WPA2PSK</authentication>',xml)
        self.assertIn('<name>Home&lt;&amp;</name>',xml)
        self.assertNotIn('WifiGuard-Python-',xml)

    def test_new_open_connection_uses_temporary_xml_without_saving(self):
        n=self.fake(dict(open=True,profile='',auth=1,cipher=0))
        n.connect_open('00000000-0000-0000-0000-000000000001','Home<&')
        self.assertEqual(n.modes,[1])
        self.assertEqual([c[0] for c in n.calls],['connect'])
        self.assertIn('<name>Home&lt;&amp;</name>',n.calls[0][1])
        self.assertNotIn('WifiGuard-Python-',n.calls[0][1])

    def test_existing_open_profile_is_reused_without_rewriting(self):
        n=self.fake(dict(open=True,profile='Home<&',auth=1,cipher=0))
        n.connect_open('00000000-0000-0000-0000-000000000001','Home<&')
        self.assertEqual(n.calls,[('connect','Home<&')])
        self.assertEqual(n.modes,[0])

    def test_unprovisioned_secure_network_never_gets_open_profile(self):
        n=self.fake(dict(open=False,profile='',auth=7,cipher=4))
        with self.assertRaises(RuntimeError):
            n.connect_open('00000000-0000-0000-0000-000000000001','Home<&')
        self.assertEqual(n.calls,[])

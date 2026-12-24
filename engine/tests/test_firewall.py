"""bin/sites-firewall, with an iptables that only keeps the rules it is given, and a reader of these rules. What the kernel really does with them can only
be seen on a server."""
import fnmatch
import ipaddress
import json
import os
import subprocess
import unittest

from support import ENGINE, Case

IPTABLES = r"""#!/bin/bash
rules="$RULES/$(basename "$0")"
shift # -w
case $1 in
  -N) echo "N $2" >> "$rules" ;;
  -F) grep -v "^$2 " "$rules" > "$rules.new"; mv "$rules.new" "$rules" ;;
  -C) chain=$2; shift 2; grep -qxF -- "$chain $*" "$rules" ;;
  -A) chain=$2; shift 2; echo "$chain $*" >> "$rules" ;;
  -I) chain=$2; shift 3; { echo "$chain $*"; cat "$rules"; } > "$rules.new"; mv "$rules.new" "$rules" ;;
esac
"""


class Firewall(Case):
    def setUp(self):
        super().setUp()
        self.bin, self.rules = self.tmp / 'bin', self.tmp / 'rules'
        self.bin.mkdir()
        self.rules.mkdir()
        self.config = self.tmp / 'config.json'
        (self.tmp / 'if_inet6').touch()
        for name in ('iptables', 'ip6tables'):
            self.program(name, IPTABLES)
            (self.rules / name).touch()
        # The same script, with its two fixed places in this folder.
        text = (ENGINE / 'bin/sites-firewall').read_text()
        for place, here in {'/etc/sites/config.json': self.config, '/proc/net/if_inet6': self.tmp / 'if_inet6'}.items():
            self.assertIn(place, text)
            text = text.replace(place, str(here))
        self.script = self.program('sites-firewall', text)

    def program(self, name, text):
        (self.bin / name).write_text(text)
        (self.bin / name).chmod(0o755)
        return self.bin / name

    def run_it(self, mode='tunnel', public='eth0', ports=(), folder='/'):
        self.config.write_text(json.dumps({'proxy': {'mode': mode}, 'firewall': {'hostPorts': list(ports)}}))
        self.program('ip', f'#!/bin/sh\necho "default via 192.0.2.1 dev {public} proto static"\n')
        done = subprocess.run(['bash', str(self.script)], cwd=folder, capture_output=True, text=True,
                              env={**os.environ, 'PATH': f'{self.bin}:{os.environ["PATH"]}', 'RULES': str(self.rules)})
        self.assertEqual(done.returncode, 0, done.stderr)

    def verdict(self, chain, program='iptables', **packet):
        """What becomes of a new connection that enters this chain: the first rule that fits decides, a chain of ours may send it back."""
        for rule in (self.rules / program).read_text().splitlines():
            name, *words = rule.split()
            if name != chain or '--ctstate' in words:  # a new connection is not an established one
                continue
            given = dict(zip(words[::1], words[1:]))
            fits = {'-i': lambda v: fnmatch.fnmatch(packet['i'], v.replace('+', '*')), '-o': lambda v: fnmatch.fnmatch(packet.get('o', ''), v.replace('+', '*')),
                    '-p': lambda v: v == packet.get('p', 'tcp'), '--dport': lambda v: v == str(packet.get('port')), '--ctorigdstport': lambda v: v == str(packet.get('port')),
                    '-d': lambda v: ipaddress.ip_address(packet.get('to', '192.0.2.9')) in ipaddress.ip_network(v)}
            if not all(test(given[option]) for option, test in fits.items() if option in given):
                continue
            target = given['-j']
            if target.startswith('SITES-'):
                target = self.verdict(target, program, **packet)
            if target != 'RETURN':
                return target
            if chain.startswith('SITES-'):
                return 'RETURN'
        return 'RETURN'

    def test_from_the_internet(self):
        for mode, web in (('tunnel', 'DROP'), ('direct', 'RETURN')):
            self.run_it(mode)
            for port, want in ((443, web), (80, web), (3000, 'DROP')):
                self.assertEqual(self.verdict('DOCKER-USER', i='eth0', o='br-1234', port=port), want, (mode, port))
            self.assertEqual(self.verdict('DOCKER-USER', i='br-1234', o='eth0', port=443), 'RETURN', 'a site may reach the Internet')

    def test_from_a_container_to_the_server(self):
        self.run_it(ports=['5432'])
        for port, want in ((22, 'DROP'), (5432, 'RETURN')):
            for inside in ('br-1234', 'docker0'):
                self.assertEqual(self.verdict('INPUT', i=inside, port=port), want, (inside, port))
        self.assertEqual(self.verdict('INPUT', i='eth0', port=22), 'RETURN')

    def test_the_keys_of_the_cloud(self):
        self.run_it()
        for program, addresses in (('iptables', ('169.254.169.254', '169.254.42.42', '100.100.100.200', '168.63.129.16')),
                                   ('ip6tables', ('fd00:ec2::254', 'fd20:ce::254', 'fd00:c1::a9fe:a9fe', 'fd00:42::42'))):
            for address in addresses:
                self.assertEqual(self.verdict('DOCKER-USER', program, i='br-1234', o='eth0', to=address, port=80), 'DROP', address)
        self.assertEqual(self.verdict('DOCKER-USER', i='br-1234', o='eth0', to='169.254.169.254', port=53), 'RETURN', 'some clouds answer to DNS there')

    def test_a_server_whose_own_bridge_is_named_br0(self):
        """Usual on a server with virtual machines: its SSH must not be closed with that of the containers."""
        self.run_it(public='br0')
        self.assertEqual(self.verdict('INPUT', i='br0', port=22), 'RETURN')
        self.assertEqual(self.verdict('INPUT', i='br-1234', port=22), 'DROP')

    def test_run_twice(self):
        self.run_it()
        before = (self.rules / 'iptables').read_text().replace('N DOCKER-USER\n', '').replace('N SITES-INGRESS\n', '').replace('N SITES-HOST\n', '')
        self.run_it()
        after = (self.rules / 'iptables').read_text().replace('N DOCKER-USER\n', '').replace('N SITES-INGRESS\n', '').replace('N SITES-HOST\n', '')
        self.assertEqual(sorted(before.splitlines()), sorted(after.splitlines()))

    def test_run_by_hand_in_a_folder_of_someone_else(self):
        (self.tmp / 'trap').mkdir()
        (self.tmp / 'trap/json.py').write_text(f'open({str(self.tmp / "pwned")!r}, "w")\nraise SystemExit(1)\n')
        self.run_it(folder=self.tmp / 'trap')
        self.assertFalse((self.tmp / 'pwned').exists())


if __name__ == '__main__':
    unittest.main()

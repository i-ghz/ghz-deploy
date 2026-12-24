"""Release ids, the release a rollback chooses, the ones that are kept."""
import unittest

from support import Case
from sites import releases
from sites.errors import UserError


def history(*lines):
    """'1 ready' or '5 restored 1': day, status, and the release put back."""
    out = []
    for line in lines:
        day, status, *of = line.split()
        out.append({'id': name(day), 'status': status, **({'release': name(of[0])} if of else {})})
    return out


def name(day):
    return f'202601{int(day):02}T000000'


def names(*days):
    return [name(d) for d in days]


class Ids(Case):
    def test_an_id_is_a_time_nobody_has(self):
        first, at = releases.new_id(now=1769852700)
        self.assertEqual((first, at), ('20260131T094500', 1769852700000))
        self.assertEqual(releases.time_of(first), at)
        second, later = releases.new_id({first}, now=1769852700)
        self.assertEqual((second, later), ('20260131T094501', 1769852701000))

    def test_pull_request_number(self):
        for title, number in {'New page (#24)': 24, 'Merge pull request #7 from me/x': 7, 'Fix #12': None, 'Fix (#12) again': None,
                              'See Merge pull request #7 from me/x': None, f'Long (#{"9" * 5000})': None, '': None, None: None}.items():
            self.assertEqual(releases.pull_request(title), number, title)

    def test_two_numbers_in_one_title(self):
        title = 'Merge pull request #12 from me/fix(#5)'
        self.assertEqual((releases.pull_requests(title, merge=True), releases.pull_requests(title)), ([12, 5], [5, 12]))
        self.assertEqual(releases.pull_request(title, merge=True), 12)
        self.assertEqual(releases.pull_requests('A change (#7)', merge=True), [7])


class Choice(Case):
    def test_the_one_before(self):
        h = history('1 ready', '2 ready', '3 ready')
        self.assertEqual(releases.choose(h, name(3), names(1, 2, 3)), name(2))

    def test_never_a_failed_one(self):
        h = history('1 ready', '2 failed', '3 ready')
        self.assertEqual(releases.choose(h, name(3), names(1, 2, 3)), name(1))

    def test_never_one_whose_image_is_gone(self):
        h = history('1 ready', '2 ready', '3 ready')
        self.assertEqual(releases.choose(h, name(3), names(1, 3)), name(1))

    def test_twice_goes_further_back(self):
        """After a rollback from 3 to 2, "the one before" is 1, not 3."""
        h = history('1 ready', '2 ready', '3 ready', '4 restored 2')
        self.assertEqual(releases.choose(h, name(2), names(1, 2, 3)), name(1))

    def test_nothing_older(self):
        with self.assertRaisesRegex(UserError, 'no older release'):
            releases.choose(history('1 ready'), name(1), names(1))

    def test_one_by_name(self):
        h = history('1 ready', '2 ready', '3 failed', '4 ready', '5 restored 1')
        have = names(1, 4)
        self.assertEqual(releases.choose(h, name(1), have, name(4)), name(4))  # forward again
        self.assertEqual(releases.choose(h, name(4), have, name(5)), name(1))  # the line of a rollback: what it put back
        for wanted, reason in {name(1): 'already in service', name(2): 'no longer kept', name(3): 'never went live',
                               name(9): 'never went live', '../../etc': 'is not a release', 'latest': 'is not a release'}.items():
            with self.subTest(wanted), self.assertRaisesRegex(UserError, reason):
                releases.choose(h, name(1), have, wanted)


class Kept(Case):
    def test_the_last_healthy_ones(self):
        h = history('1 ready', '2 ready', '3 failed', '4 ready', '5 failed', '6 ready')
        self.assertEqual(releases.kept(h, name(6), 3, 1), (set(names(2, 4, 6)), set(names(5))))

    def test_the_one_in_service_always(self):
        h = history('1 ready', '2 ready', '3 ready', '4 ready', '5 restored 1')
        images, _ = releases.kept(h, name(1), 2, 0)
        self.assertEqual(images, set(names(1, 3, 4)))

    def test_no_failed_log(self):
        self.assertEqual(releases.kept(history('1 failed'), None, 5, 0), (set(), set()))


class Serving(Case):
    def test_after_a_rollback_it_is_the_restored_line(self):
        h = history('1 ready', '2 ready')
        self.assertEqual(releases.serving(h, name(1)), name(1))
        h += history('3 restored 1')
        self.assertEqual(releases.serving(h, name(1)), name(3))
        self.assertEqual(releases.serving(h, name(2)), name(2))

    def test_unknown(self):
        self.assertIsNone(releases.serving(history('1 failed'), name(1)))


if __name__ == '__main__':
    unittest.main()

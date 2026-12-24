"""The rule that decides what may be deployed: only pull requests merged on GitHub.

Every commit added to the branch since the last trusted one must be
  1. signed by GitHub: made by github.com, not pushed from a computer,
  2. the merge of a pull request, named by its number in the title,
  3. equal to "the branch before it + that pull request", computed again here with git merge-tree. A file edited on
     github.com is signed too: this is what tells it from a merge.
Anything else is refused, and the merges after it wait until a person accepts it. When GitHub does not answer, nothing is
decided: CommandFailed goes up and the next minute tries again.
"""
from typing import NamedTuple, Optional

from .releases import pull_requests
from .shell import CommandFailed


class Refusal(NamedTuple):
    commit: str
    reason: str


def refusal(repo, trusted, head) -> Optional[Refusal]:
    """The first commit between `trusted` and `head` that is not a merged pull request, or None."""
    if not repo.contains(trusted, head):
        return Refusal(head, f'the history of {repo.branch} was rewritten: the version in service is no longer part of it')
    for commit in repo.git('rev-list', '--first-parent', '--reverse', f'{trusted}..{head}').split():
        reason = why_not(repo, commit)
        if reason:
            return Refusal(commit, reason)
    return None


def why_not(repo, commit):
    if not repo.signed_by_github(commit):
        return 'not signed by GitHub: pushed directly, or merged with "Rebase and merge"'
    numbers = pull_requests(repo.title(commit), repo.is_merge(commit))
    if not numbers:
        return 'no pull request number in its title'
    # Whoever opens a pull request chooses its title and the name of its branch, and can put another number there. The content
    # decides: one of the numbers must be the pull request that was merged.
    reasons = []
    for number in numbers:
        reason = not_this_one(repo, commit, number)
        if not reason:
            return None
        reasons.append(reason)
    return reasons[0]


def not_this_one(repo, commit, number):
    """Why this commit is not the merge of that pull request, or None when it is."""
    head = repo.fetch_pull_request(number)
    if not head:
        return f'pull request #{number} was not found on GitHub'
    try:
        tree = repo.git('merge-tree', '--write-tree', f'{commit}^1', head).split('\n')[0]
    except CommandFailed:
        return f'pull request #{number} does not merge cleanly here'
    if tree != repo.git('rev-parse', f'{commit}^{{tree}}'):
        return f'its content is not the one of pull request #{number}'
    return None

# Working on whybench

- **Never merge.** Do not run `git merge`, merge or rebase other branches into the working
  branch, or merge pull requests. Commit and push to the working branch only; Harsh does every
  merge. If a push is rejected because the remote has new commits, stop and say so.
- **A merge link every time.** After every push, make sure an open pull request from the working
  branch to `master` exists (open one if not) and give Harsh its link.
- **Start fresh after a merge.** Once the branch's pull request is merged, restart the branch
  from the latest `master` before new work.
- Keep it simple: when something is replaced, delete the old code and docs rather than leaving
  them behind with pointers.

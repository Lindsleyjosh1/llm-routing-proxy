# GitHub Setup and Branch Protection

This project includes CI at:
- `.github/workflows/ci.yml`

The CI job name is:
- `test`

Use this job as a required status check in branch protection.

## 1) Add Git Remote

If this local repo has no remote yet:

```bash
git remote add origin https://github.com/<owner>/<repo>.git
git push -u origin master
```

If your default branch is `main`, push that instead.

## 2) Apply Branch Protection with Script

Run:

```bash
./scripts/set-branch-protection.sh
```

Optional branch override:

```bash
./scripts/set-branch-protection.sh main
```

The script configures:
- required status checks (`test`) with strict mode
- required pull request review (1 approval)
- stale review dismissal
- admin enforcement
- linear history requirement
- force-push and delete protection
- required conversation resolution

If GitHub returns `403` due plan limitations on private repositories:
- continue using `./scripts/check.sh` as a local merge/deploy gate
- install local pre-push checks with `./scripts/install-pre-push-hook.sh`
- keep CI enabled for visibility
- enable required status checks later once plan/settings allow branch protection

## 3) Verify

In GitHub UI:
- Repository Settings -> Branches -> Branch protection rules
- Confirm the rule is applied to your default branch
- Confirm `test` is required

## 4) PR Merge Gate

With protection in place, pull requests cannot merge unless CI passes.

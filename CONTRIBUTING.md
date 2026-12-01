# Contributing to AI Investment Pantheon

Use the [issue forms](https://github.com/PeiXF/ai-investment-pantheon/issues/new/choose) for bug reports, questions and suggestions. Follow the [security policy](SECURITY.md) to report a vulnerability privately. For a code or documentation change, open a pull request describing the change and how you tested it.

## Sign the CLA

AI Investment Pantheon was formerly named Pondux, and the agreement keeps that name. Read the [Pondux Contributor License Agreement v1.0](CLA.md). Each external author signs once for this version by posting the following sentence as a comment on their pull request, using the GitHub account associated with their commits.

> I have read and agree to the Pondux Contributor License Agreement v1.0.

The CLA Assistant records your GitHub identity, comment reference, pull request and date in the public `cla-signatures` branch. It checks signatures again when commits change. Comment `recheck` to retry. Keep personal contact details out of signature comments.

If an employer or organization owns the contribution, have an authorized representative identify the rights holder and confirm the covered accounts and contributions in writing. The maintainer verifies that authorization separately. List the source and license of any third-party material.

Before merge, the maintainer checks the **CLA signature** result, organization authority where applicable, and the source of third-party material. The bot reads the first 100 commits and can miss co-authors or authors without linked GitHub accounts. Compare the signed accounts with the actual contributors. For anyone the bot misses, obtain their explicit versioned signature and record the evidence on the PR before merging.

When enabling the workflow on the default branch, select its **CLA signature** check as required in the branch rules. For a new agreement version, use a new versioned document, signing statement and signature file, and retain the prior record.

## Test changes

Run `python -m pytest -q`. When runtime code or the AI Investment Pantheon skill changes, run `python -B scripts/build_codex_skill.py` and `python -B scripts/build_codex_marketplace.py` before testing. [Development guide](docs/development.md)

## 中文说明

欢迎直接提交问题和建议。外部作者提交代码、文档或其他拟收入项目的内容时，请先阅读上方链接的 CLA，用与提交关联的 GitHub 账号在 PR 单独回复英文签署语句。每个协议版本签一次，签署记录会公开保存。组织拥有权利时，另请授权代表书面确认具体范围。请在 PR 列明第三方材料及其许可证。维护者在合并前核对签署结果、权利来源与测试结果。

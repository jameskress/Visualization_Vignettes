# Contributing to Visualization Vignettes

First off, thank you for considering contributing! This repository is an effort to create a "cookbook" of examples that help researchers and developers around the world effectively use visualization tools like ParaView and VisIt. We also work to evangelize in situ processing, and provide an in situ app and examples to help inform and teach others. Your contributions make this resource more powerful and useful for everyone.

We welcome contributions of all kinds, from fixing typos to adding brand-new visualization examples.

## Code of Conduct

To ensure a welcoming and positive environment, we expect all contributors to adhere to a code of conduct.

[*Our Code of Conduct*](CODE_OF_CONDUCT.md)

## How Can I Contribute?

There are several ways you can contribute to this project:

* **Reporting Bugs:** If you find an error in a script or a mistake in the documentation, please let us know.

* **Suggesting Enhancements:** If you have an idea for a new vignette, a better way to explain a concept, or a feature to add to an existing example, we'd love to hear it.

* **Submitting a Pull Request:** If you want to directly contribute code, documentation, or new examples, this is the way to go.

### Using GitHub Issues

For reporting bugs or suggesting enhancements, the best place is the [GitHub Issue Tracker](https://github.com/jameskress/Visualization_Vignettes/issues).

* **Check existing issues** first to see if someone has already reported your issue or suggested your idea.

* **Be descriptive:** For bug reports, please include your operating system or cluster environment, the software versions you were using, steps to reproduce the error, and any error messages. For enhancement suggestions,
clearly explain the problem you're trying to solve and how your idea helps.

## Your First Code Contribution

Ready to add or modify a vignette? Here is the standard workflow for submitting your changes.

### 1. Fork and Clone the Repository

1. **Fork** this repository on GitHub to create your own personal copy.

2. **Clone** your fork to your local machine:

   ```
   git clone [https://github.com/YOUR-USERNAME/Visualization_Vignettes.git](https://github.com/YOUR-USERNAME/Visualization_Vignettes.git)
   cd Visualization_Vignettes

   ```

### 2. Create a New Branch

Create a descriptive branch name for your work. This keeps your changes organized and separate from the `main` branch.

```
# Example for a new ParaView vignette for oceanography data
git checkout -b feature/paravidin-ocean-slice

# Example for fixing a bug in a VisIt script
git checkout -b fix/visit-script-path-error

```

### 3. Make Your Changes

This is where you'll add your new scripts, update documentation, or fix bugs.

**Guidelines for a Good Vignette:**

* **Self-Contained:** If possible, place your new example in its own directory (e.g., `ParaView_Vignettes/MyNewExample/`).

* **Add a `README.md`:** Every new vignette directory should contain a `README.md` file that explains:

  * What the vignette demonstrates.

  * Any prerequisite data or software needed.

  * Clear, step-by-step instructions on how to run the example.

* **Comment Your Code:** Whether it's a Python script for `pvpython` or a batch script, add comments to explain complex or non-obvious parts.

* **Use Existing Conventions:** Look at the other vignettes to see the established structure and style.

### 4. Set Up the Style Checks (once per clone)

The repository checks code style and common mistakes with
[pre-commit](https://pre-commit.com): Black and Flake8 for Python, shellcheck
for shell scripts, YAML and JSON syntax, trailing whitespace, the CI
workflow scripts, and passwords, tokens or keys
([gitleaks](https://github.com/gitleaks/gitleaks)). Install it once in your
clone; after that the checks run on the files you change every time you
commit, and a commit that fails them is stopped so you can fix it (many fixes,
such as formatting, are applied for you; add them and commit again). The first
run takes a few minutes, because it installs the tools.

```
pip install pre-commit
pre-commit install
```

To check your changes without committing (list the files you changed, for example):

```
pre-commit run --files Miniapps/gray-scott/scripts/perf_report.py README.md
```

The check for secrets in this command reads staged changes only, whatever files
you list: run `git add` on them first, or it passes without reading them.

Pull requests run the same checks in CI (the "Lint" workflow), on the files
they change, and look for secrets in every commit of the pull request.

The scan is a safety net, not proof that there is no secret. It looks for known
patterns in the lines each commit adds. It does not see:

- files it skips by name, such as images, PDF, Word and Excel files, `.bin`,
  `.gltf`, fonts, common lock files, installed packages (`node_modules`),
  bundled JavaScript libraries (jQuery, Plotly) and `.gitleaks.toml` itself.
  The full list is `paths` in the first `[allowlist]` of
  [gitleaks' own settings](https://github.com/gitleaks/gitleaks/blob/v8.30.1/config/gitleaks.toml);
- compressed content, such as `.zip` and `.pptx`;
- text saved as UTF-16, which Windows PowerShell's `>` writes;
- a secret that only shows as one together with lines that did not change, such
  as a new key between old `BEGIN` and `END` lines;
- file names, commit messages and pull request text.

The commit-time check also misses files that git calls binary, and files renamed
from a skipped name; the pull request scan reads those.

If the scan finds a real secret, take it out of the commit itself, not in a
later one. If it was already pushed, treat it as public: replace it at the
service it belongs to. If the match is a false alarm, such as a made-up value
in a test, add the comment `gitleaks:allow` to that line in the commit that
added it (amend or rebase, because the scan reads each commit as it was
written), and say why in the pull request. A JSON file cannot hold a comment:
allow the rule for that file in `.gitleaks.toml` at the top of the repository
instead, with the rule and file from the report. One value can match several
rules, and gitleaks may name the second only once the first is allowed: run the
check again, and add each rule it names to `targetRules`:

```toml
[extend]
useDefault = true

[[allowlists]]
description = "why this is not a secret"
targetRules = ["generic-api-key"]
paths = ['''^path/to/file\.json$''']
```

Keep the `[extend]` lines: without them the file replaces every rule, and the
scan finds nothing or fails.

Do not use `.gitleaksignore`: an entry names one line number, usually in one
commit. The merge into `master` shows the line again, as part of the merge
commit and perhaps at a new line number. The entry may then no longer match,
and the scan of `master` fails although the pull request passed.

The commit-time check finds nothing if git is set to always use color
(`color.ui` or `color.diff` set to `always`); use `auto`, the default. It also
finds nothing when git prints a warning, for example about a line in
`.gitattributes`; the pull request scan fails then.

### 5. Commit and Push Your Changes

Commit your changes with a clear and descriptive message.

```
git add .
git commit -m "feat: Add new ParaView vignette for 3D slicing of ocean data"
git push origin feature/paraview-ocean-slice

```

### 6. Open a Pull Request

1. Go to the [Visualization Vignettes repository on GitHub](https://github.com/jameskress/Visualization_Vignettes).

2. You will see a prompt to create a Pull Request from your recently pushed branch.

3. Fill out the Pull Request template:

   * Give it a clear title.

   * In the description, explain *what* you changed and *why*.

   * If your PR resolves an existing issue, link to it (e.g., "Closes #12").

4. Submit the Pull Request. A maintainer will review your contribution, provide feedback, and merge it when it's ready.

Thank you for helping make scientific visualization more accessible!

# KGVS paper draft

**Use in Overleaf:** zip this folder, then New Project > Upload Project. Main file: `main.tex`, compiler: pdfLaTeX.

| File | Content |
|---|---|
| `main.tex` | Packages, title, order of the sections |
| `sections/` | One file per section. Write your text here |
| `references.bib` | All 53 references of the thesis, same keys |
| `figures/kgvs_architecture.pdf` | Picture of the system |
| `acl.sty`, `acl_natbib.bst` | Official ACL style. Do not edit |

- Red notes `\todo{...}` say what belongs in each place. Replace them with your text.
- Lines that start with `%` hold numbers and suggested citations. They are not printed.
- Cite with `\citet{key}` for "Niu et al. (2024)" and `\citep{key}` for "(Niu et al., 2024)".
- KGVS is KGVS 2 of the thesis, KGVS-base is KGVS 1. The base version is used for comparison and for the evidence ablations.
- `main.tex` is set to `preprint`, so the author names are visible. Change it to `review` before an anonymous submission.
- Goal: 8 pages without references, limitations and appendix. Check the call for papers for the exact rules.
- `\nocite{*}` in `main.tex` prints all references for now. Delete it before submitting.

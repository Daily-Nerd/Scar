# Changelog

## [0.43.0](https://github.com/Daily-Nerd/Scar/compare/v0.42.0...v0.43.0) (2026-12-29)


### ⚠ BREAKING CHANGES

* **stats:** for logs holding command firings, armed_firings, compliance F, V, rate and top_scar, and the verdicts_expected, unresolved, unplaceable and completeness figures can move. A scar shown only before commands now reports violations: null instead of 0. armed_unknown no longer includes command rows.
* **stats:** stats per_scar[].violations is null when armed_firings is 0, and no longer includes violations that had no earlier armed firing. Those are in violations_unmatched.

### Features

* **gc:** keep per-scar counts when old firings are trimmed ([#570](https://github.com/Daily-Nerd/Scar/issues/570)) ([c659151](https://github.com/Daily-Nerd/Scar/commit/c65915146666e00f356ad35091d3fdb056c7d96d))
* **stats:** report per-scar and stage counts for a chosen set of repositories ([#573](https://github.com/Daily-Nerd/Scar/issues/573)) ([9a3239e](https://github.com/Daily-Nerd/Scar/commit/9a3239e292bf81560c45ae9fd02a6418d36a7d6f)), closes [#568](https://github.com/Daily-Nerd/Scar/issues/568)


### Bug Fixes

* **cli:** stop quietly when the reader of stdout goes away ([#566](https://github.com/Daily-Nerd/Scar/issues/566)) ([dd950d6](https://github.com/Daily-Nerd/Scar/commit/dd950d6ae4ee6821e26500f8bbadc025c9392347)), closes [#551](https://github.com/Daily-Nerd/Scar/issues/551)
* **stats:** do not count reminders shown before commands as judgeable ([#572](https://github.com/Daily-Nerd/Scar/issues/572)) ([e2e50ff](https://github.com/Daily-Nerd/Scar/commit/e2e50ff7da51181ced92fc079a158aec5ab197ff)), closes [#571](https://github.com/Daily-Nerd/Scar/issues/571)
* **stats:** report a scar that cannot be judged as not measurable ([#569](https://github.com/Daily-Nerd/Scar/issues/569)) ([ceceedc](https://github.com/Daily-Nerd/Scar/commit/ceceedc98fc2e33163d1127115f490fb08d5590c)), closes [#544](https://github.com/Daily-Nerd/Scar/issues/544)

## [0.42.0](https://github.com/Daily-Nerd/Scar/compare/v0.41.0...v0.42.0) (2026-12-20)


### Features

* **hooks:** compare sessions with and without automatic reminders ([#564](https://github.com/Daily-Nerd/Scar/issues/564)) ([1008e1c](https://github.com/Daily-Nerd/Scar/commit/1008e1c9e356210d15d0761292e0b98a2676146e)), closes [#563](https://github.com/Daily-Nerd/Scar/issues/563)
* **hooks:** distinguish new violation matches from text already present ([#562](https://github.com/Daily-Nerd/Scar/issues/562)) ([84ef8ee](https://github.com/Daily-Nerd/Scar/commit/84ef8ee6980ade0d772b86685d23770ebda62110)), closes [#561](https://github.com/Daily-Nerd/Scar/issues/561)
* **hooks:** record a hashed session key, and keep the raw session id out of Scar state ([#548](https://github.com/Daily-Nerd/Scar/issues/548)) ([0322a15](https://github.com/Daily-Nerd/Scar/commit/0322a152de6ea1d2197a036741d78c23b31374e9))
* **hooks:** record opt-in Bash checks after a scar fires ([#560](https://github.com/Daily-Nerd/Scar/issues/560)) ([6e60c23](https://github.com/Daily-Nerd/Scar/commit/6e60c23d1497d042187a474ccdf5c88b233738bb)), closes [#550](https://github.com/Daily-Nerd/Scar/issues/550)

## [0.41.0](https://github.com/Daily-Nerd/Scar/compare/v0.40.0...v0.41.0) (2026-12-19)


### ⚠ BREAKING CHANGES

* **model:** `scar lint` exits 1, and these shapes no longer read as before. (1) A scalar key with nothing after the colon and no deeper-indented next line: id, type, title, severity, promoted_from, status, confidence, created, promoted_by, promoted_by_source, condition, review_after, review_after_firings, violation, revives_if, amends_base. An empty `status:` no longer reads as `active`. (2) The same keys with "" or ''. (3) Comment-only values (`key: # x`) for fields that strip inline comments. (4) Empty or quoted-empty list items: path, pattern, symbol, command, commit, pr, issue, incident, note, url. (5) Malformed numbers: id, confidence, review_after_firings (abc or negative). (6) An empty column-0 promotion_act or promotion_receipt. (7) A next line at the same or lower indent after an empty key is read as its own key, not as the value. Commands that rewrite a scar with an unreadable field now refuse with a message instead of writing it.

### Features

* **candidates:** record when a pending candidate matches real work ([#541](https://github.com/Daily-Nerd/Scar/issues/541)) ([6cf4043](https://github.com/Daily-Nerd/Scar/commit/6cf4043e265776a35b8af1f3809bbc21ff0850e3)), closes [#536](https://github.com/Daily-Nerd/Scar/issues/536)
* **cli:** pin the store with a global --root and let check match by directory overlap ([#537](https://github.com/Daily-Nerd/Scar/issues/537)) ([5837093](https://github.com/Daily-Nerd/Scar/commit/58370933572afc9f4cc282ac177cce13a7e1868d)), closes [#535](https://github.com/Daily-Nerd/Scar/issues/535)


### Bug Fixes

* **model:** read an empty frontmatter key as empty, never as the next line ([#533](https://github.com/Daily-Nerd/Scar/issues/533)) ([d8f6586](https://github.com/Daily-Nerd/Scar/commit/d8f6586d7d48b524eeae3b04461e5d3bc8f2d66f)), closes [#532](https://github.com/Daily-Nerd/Scar/issues/532)
* **state:** give Scar's state its own name, ~/.scar/state, without moving any data ([#539](https://github.com/Daily-Nerd/Scar/issues/539)) ([aaf0b22](https://github.com/Daily-Nerd/Scar/commit/aaf0b224d54bf0f9fc322032283d63861386ba59)), closes [#538](https://github.com/Daily-Nerd/Scar/issues/538)

## [0.40.0](https://github.com/Daily-Nerd/Scar/compare/v0.39.0...v0.40.0) (2026-12-17)


### Features

* **promote:** amendment candidates for active scars ([#530](https://github.com/Daily-Nerd/Scar/issues/530)) ([a53b654](https://github.com/Daily-Nerd/Scar/commit/a53b654491a051da3689e50fc59f9614e1af2036)), closes [#528](https://github.com/Daily-Nerd/Scar/issues/528)


### Bug Fixes

* **ci:** install scar in the lint-only action from the hash-verified lock ([#526](https://github.com/Daily-Nerd/Scar/issues/526)) ([507f026](https://github.com/Daily-Nerd/Scar/commit/507f026f7e93c24e738b0f3c9f660f59c11a6ddc)), closes [#525](https://github.com/Daily-Nerd/Scar/issues/525)


### Performance Improvements

* **orphan:** judge each pattern anchor once per run ([#531](https://github.com/Daily-Nerd/Scar/issues/531)) ([c8ccd11](https://github.com/Daily-Nerd/Scar/commit/c8ccd111306804faf123b533105b87fe889798ca)), closes [#529](https://github.com/Daily-Nerd/Scar/issues/529)

## [0.39.0](https://github.com/Daily-Nerd/Scar/compare/v0.38.2...v0.39.0) (2026-12-14)


### Features

* **ci:** check the pull request diff against scars in the reusable workflow ([#523](https://github.com/Daily-Nerd/Scar/issues/523)) ([66ed772](https://github.com/Daily-Nerd/Scar/commit/66ed772693a73e3e6c8d88b542e9025004d86b5f)), closes [#521](https://github.com/Daily-Nerd/Scar/issues/521)


### Bug Fixes

* **ci:** install scar and its dependencies from a hash-verified lock in the reusable workflow ([#522](https://github.com/Daily-Nerd/Scar/issues/522)) ([879e724](https://github.com/Daily-Nerd/Scar/commit/879e724be28e3b9aac0717da5ef75e61c6f061e2))

## [0.38.2](https://github.com/Daily-Nerd/Scar/compare/v0.38.1...v0.38.2) (2026-12-06)


### Bug Fixes

* **hooks:** a wrong-typed payload field is rejected at the boundary instead of crashing the hook ([#517](https://github.com/Daily-Nerd/Scar/issues/517)) ([3595f2b](https://github.com/Daily-Nerd/Scar/commit/3595f2b6c3ad3f6728e15ac120c215150230bc74))
* **lint:** the signing obligation keys on a pinned pre-signing set, not on the scar's own id ([#516](https://github.com/Daily-Nerd/Scar/issues/516)) ([57b8fd6](https://github.com/Daily-Nerd/Scar/commit/57b8fd61a4d31d70027f0253693ced4d63d383e3)), closes [#513](https://github.com/Daily-Nerd/Scar/issues/513)


### Documentation

* **trust:** state who may make a scar active, and give the scars-only exemption its real reason ([#515](https://github.com/Daily-Nerd/Scar/issues/515)) ([46fe65f](https://github.com/Daily-Nerd/Scar/commit/46fe65fed23434bdcacb4759b990d60e740303f1))

## [0.38.1](https://github.com/Daily-Nerd/Scar/compare/v0.38.0...v0.38.1) (2026-12-06)


### Bug Fixes

* **hooks:** recorded hook failures keep the frame that raised, so they can be traced ([#509](https://github.com/Daily-Nerd/Scar/issues/509)) ([5534b1c](https://github.com/Daily-Nerd/Scar/commit/5534b1c1b9700e1dc6a9745c1c2d53ceaa581395))
* **install:** refusing to choose among several hosts exits 2 instead of 0 ([#508](https://github.com/Daily-Nerd/Scar/issues/508)) ([defaa38](https://github.com/Daily-Nerd/Scar/commit/defaa382631b794110c30d684e478f8ab38ba377)), closes [#502](https://github.com/Daily-Nerd/Scar/issues/502)
* **lint:** an unreadable scar file is a per-file lint error, not a traceback ([#511](https://github.com/Daily-Nerd/Scar/issues/511)) ([38206a4](https://github.com/Daily-Nerd/Scar/commit/38206a4d0cca5734fec612d5ce9b920a808a1d91))
* **review-queue:** every row is keyed by the scar file, so an id-less scar never renders as None ([#507](https://github.com/Daily-Nerd/Scar/issues/507)) ([e747a1f](https://github.com/Daily-Nerd/Scar/commit/e747a1f64412ee77119f822caa44f438fc8361a0)), closes [#499](https://github.com/Daily-Nerd/Scar/issues/499)


### Documentation

* **site:** the docs site social card carries the v1.1 tagline ([#505](https://github.com/Daily-Nerd/Scar/issues/505)) ([3c6ff5d](https://github.com/Daily-Nerd/Scar/commit/3c6ff5d05b8e0dc5d161574d7623f9316ad706ab)), closes [#504](https://github.com/Daily-Nerd/Scar/issues/504)

## [0.38.0](https://github.com/Daily-Nerd/Scar/compare/v0.37.3...v0.38.0) (2026-12-04)


### ⚠ BREAKING CHANGES

* **lint:** scar lint --fail-orphans and --fail-partial-rot exit 1 when the verdict rests on symbol anchors that could not be checked (no [symbols] extra). Pass --allow-unchecked-symbols or install the extra.

### Bug Fixes

* **lint:** lint gates check symbol anchors instead of counting them as live ([#496](https://github.com/Daily-Nerd/Scar/issues/496)) ([a1260f1](https://github.com/Daily-Nerd/Scar/commit/a1260f1cbdc99ab13e31862193db6c0c5ccdac33))

## [0.37.3](https://github.com/Daily-Nerd/Scar/compare/v0.37.2...v0.37.3) (2026-12-03)


### Bug Fixes

* **cli:** draft-check --json prints one object on every path ([#493](https://github.com/Daily-Nerd/Scar/issues/493)) ([4cdc5dc](https://github.com/Daily-Nerd/Scar/commit/4cdc5dcf8d187b538d3befdb4fa2f241e535fa63))
* **cli:** machine-channel commands report argument errors as JSON instead of a ChannelError traceback ([#495](https://github.com/Daily-Nerd/Scar/issues/495)) ([bc986b2](https://github.com/Daily-Nerd/Scar/commit/bc986b2ceb47429afd9dfe808c8f4694108441cb)), closes [#494](https://github.com/Daily-Nerd/Scar/issues/494)
* **hosts:** host presence means one thing for hooks and skills, and the repo guard lives at the writer ([#485](https://github.com/Daily-Nerd/Scar/issues/485)) ([34125a7](https://github.com/Daily-Nerd/Scar/commit/34125a74c8b7514e0979f3c6025d8ffc0c4dbf50)), closes [#484](https://github.com/Daily-Nerd/Scar/issues/484)

## [0.37.2](https://github.com/Daily-Nerd/Scar/compare/v0.37.1...v0.37.2) (2026-12-03)


### Bug Fixes

* **cli:** every command declares its output channel, and human output always goes through rich ([#482](https://github.com/Daily-Nerd/Scar/issues/482)) ([fa15524](https://github.com/Daily-Nerd/Scar/commit/fa155248575e9de42fd57cba4bee10cbb56a604e)), closes [#481](https://github.com/Daily-Nerd/Scar/issues/481)

## [0.37.1](https://github.com/Daily-Nerd/Scar/compare/v0.37.0...v0.37.1) (2026-12-02)


### Bug Fixes

* **store:** every scar rewrite keeps the file's line endings ([#466](https://github.com/Daily-Nerd/Scar/issues/466)) ([6d2c635](https://github.com/Daily-Nerd/Scar/commit/6d2c635b311a1767ba381a4181e380438ff4f541)), closes [#464](https://github.com/Daily-Nerd/Scar/issues/464)
* **text:** no em-dashes in shipped text, and the name written as Scar ([#475](https://github.com/Daily-Nerd/Scar/issues/475)) ([ad51713](https://github.com/Daily-Nerd/Scar/commit/ad51713f70424369754169b2d64ed50d1f3ca362))


### Documentation

* call it Scar and use one tagline everywhere ([#474](https://github.com/Daily-Nerd/Scar/issues/474)) ([fb9a3a5](https://github.com/Daily-Nerd/Scar/commit/fb9a3a544b49f43fd8f032f370b13389d7ae2318))
* **site:** a designed front page, visual system and README ([#470](https://github.com/Daily-Nerd/Scar/issues/470)) ([613b909](https://github.com/Daily-Nerd/Scar/commit/613b9091e5112529d6ab1f53edf0fda8c702ad93))

## [0.37.0](https://github.com/Daily-Nerd/Scar/compare/v0.36.0...v0.37.0) (2026-12-02)


### Features

* **lifecycle:** stamp the actor on every status change and record rewrite ([#458](https://github.com/Daily-Nerd/Scar/issues/458)) ([37fecda](https://github.com/Daily-Nerd/Scar/commit/37fecda1731edebc7b74eb9292170472f584dc4a))

## [0.36.0](https://github.com/Daily-Nerd/Scar/compare/v0.35.0...v0.36.0) (2026-12-02)


### Features

* **ci:** let callers of the reusable workflow choose the runner ([#455](https://github.com/Daily-Nerd/Scar/issues/455)) ([204b24e](https://github.com/Daily-Nerd/Scar/commit/204b24ec84ee58579f175e0683e14969a210b020))

## [0.35.0](https://github.com/Daily-Nerd/Scar/compare/v0.34.0...v0.35.0) (2026-12-01)


### Features

* **ci:** ship a versioned reusable workflow so consumers stop copying CI YAML ([#450](https://github.com/Daily-Nerd/Scar/issues/450)) ([9de573a](https://github.com/Daily-Nerd/Scar/commit/9de573a5657fae912d26c4dfac582ff2dc2e1d19)), closes [#449](https://github.com/Daily-Nerd/Scar/issues/449)
* **lifecycle:** one table owns status policy, and scar reactivate reaches active ([#451](https://github.com/Daily-Nerd/Scar/issues/451)) ([67644a5](https://github.com/Daily-Nerd/Scar/commit/67644a5a23966161406187f6bb31feb38a277dc8))
* **orphan:** fix-renames records an evidence note, and the write gate requires one ([#446](https://github.com/Daily-Nerd/Scar/issues/446)) ([f10b882](https://github.com/Daily-Nerd/Scar/commit/f10b882f44283c58b8d14285cd846b8d7c29cacf))


### Bug Fixes

* **hooks:** make every firing row declare its per-call keys ([#444](https://github.com/Daily-Nerd/Scar/issues/444)) ([a5ffdac](https://github.com/Daily-Nerd/Scar/commit/a5ffdac060d69d6a7e5796015dbd23d1b8071306))
* **hooks:** route every hook entrypoint through one fail-open wrapper ([#447](https://github.com/Daily-Nerd/Scar/issues/447)) ([4d05f93](https://github.com/Daily-Nerd/Scar/commit/4d05f93be1b959564be8e176fa473b363641ac37))
* **release:** stop release-please rewriting a workflow file ([#452](https://github.com/Daily-Nerd/Scar/issues/452)) ([effc2b1](https://github.com/Daily-Nerd/Scar/commit/effc2b168408a563e175152d7cae84b058170200))

## [0.34.0](https://github.com/Daily-Nerd/Scar/compare/v0.33.0...v0.34.0) (2026-11-21)


### Features

* **promote:** reanchor --apply and orphan --fix-renames sign in place when the scar is signed ([#435](https://github.com/Daily-Nerd/Scar/issues/435)) ([fb31b06](https://github.com/Daily-Nerd/Scar/commit/fb31b0610e7c445d6bac9d9d89f0ae45b1d2a443)), closes [#434](https://github.com/Daily-Nerd/Scar/issues/434)


### Bug Fixes

* **promote:** refuse to sign over unreadable scar files and share one definition of the act line ([#440](https://github.com/Daily-Nerd/Scar/issues/440)) ([0ae1694](https://github.com/Daily-Nerd/Scar/commit/0ae16940f5030faca60e0715dd0d15bc722e857e))


### Documentation

* **spec:** specify signed promotion and correct the re-signing guidance ([#438](https://github.com/Daily-Nerd/Scar/issues/438)) ([4b59449](https://github.com/Daily-Nerd/Scar/commit/4b594493d948e4d979c6e94f91f1b4447c53f562)), closes [#437](https://github.com/Daily-Nerd/Scar/issues/437)

## [0.33.0](https://github.com/Daily-Nerd/Scar/compare/v0.32.0...v0.33.0) (2026-11-21)


### Features

* **promote:** scar resign signs an active scar's record again ([#426](https://github.com/Daily-Nerd/Scar/issues/426)) ([5f5e130](https://github.com/Daily-Nerd/Scar/commit/5f5e1308573f60a3e73a68212f4a3a825828af3d))


### Bug Fixes

* **cli:** terminal output shows every line the plain output shows ([#433](https://github.com/Daily-Nerd/Scar/issues/433)) ([d49ae51](https://github.com/Daily-Nerd/Scar/commit/d49ae51826be0570f9ade8965ef775aed64782e2))
* **hooks:** fail open at the dispatcher and show the age of recorded failures ([#431](https://github.com/Daily-Nerd/Scar/issues/431)) ([086f454](https://github.com/Daily-Nerd/Scar/commit/086f4543336b38e2b26007d9f4b2349909864e42)), closes [#428](https://github.com/Daily-Nerd/Scar/issues/428)

## [0.32.0](https://github.com/Daily-Nerd/Scar/compare/v0.31.0...v0.32.0) (2026-11-20)


### Features

* **lint:** warn when a candidate's record will not fit the signer's limits ([#422](https://github.com/Daily-Nerd/Scar/issues/422)) ([9b0c722](https://github.com/Daily-Nerd/Scar/commit/9b0c7229547db6d3a522f775a9025f8a17f058cc))


### Bug Fixes

* **hooks:** record internal hook failures instead of discarding them ([#423](https://github.com/Daily-Nerd/Scar/issues/423)) ([89d639c](https://github.com/Daily-Nerd/Scar/commit/89d639c3fe9328f206faae75fed87876971df9f6)), closes [#420](https://github.com/Daily-Nerd/Scar/issues/420)

## [0.31.0](https://github.com/Daily-Nerd/Scar/compare/v0.30.0...v0.31.0) (2026-11-20)


### Features

* **store:** one write gate for active scar files that keeps a signed act matching ([#413](https://github.com/Daily-Nerd/Scar/issues/413)) ([7f4c6d0](https://github.com/Daily-Nerd/Scar/commit/7f4c6d0d7fdd445913b29fdf09baeface7c26085))


### Bug Fixes

* **cli:** print values in a terminal as data, never as rich markup ([#416](https://github.com/Daily-Nerd/Scar/issues/416)) ([cbcd006](https://github.com/Daily-Nerd/Scar/commit/cbcd0066ad488dae300a88714e393f120934e0c7)), closes [#414](https://github.com/Daily-Nerd/Scar/issues/414)

## [0.30.0](https://github.com/Daily-Nerd/Scar/compare/v0.29.1...v0.30.0) (2026-11-20)


### Features

* **lint:** report a promotion act that no longer matches its record ([#410](https://github.com/Daily-Nerd/Scar/issues/410)) ([d8dc89a](https://github.com/Daily-Nerd/Scar/commit/d8dc89a55de3c0a066f11f88f2d791976c893c93)), closes [#409](https://github.com/Daily-Nerd/Scar/issues/409)


### Bug Fixes

* **lint:** say only what the over-escape check proves and offer both respellings ([#408](https://github.com/Daily-Nerd/Scar/issues/408)) ([3d01d66](https://github.com/Daily-Nerd/Scar/commit/3d01d66d353232699ed50aacf98897872ad5472c)), closes [#407](https://github.com/Daily-Nerd/Scar/issues/407)

## [0.29.1](https://github.com/Daily-Nerd/Scar/compare/v0.29.0...v0.29.1) (2026-11-19)


### Bug Fixes

* **harvest:** keep identifiers and code spans verbatim in candidate titles ([#403](https://github.com/Daily-Nerd/Scar/issues/403)) ([657e752](https://github.com/Daily-Nerd/Scar/commit/657e752a52e7955302f9d69b33b0c597cf437438)), closes [#402](https://github.com/Daily-Nerd/Scar/issues/402)
* **lint:** reject over-escaped regex fields and dead candidate patterns ([#405](https://github.com/Daily-Nerd/Scar/issues/405)) ([fa54514](https://github.com/Daily-Nerd/Scar/commit/fa54514666ff4ec318f0999ac49f7eeed77d2271)), closes [#404](https://github.com/Daily-Nerd/Scar/issues/404)
* **model:** read authors through one flow-list parser ([#400](https://github.com/Daily-Nerd/Scar/issues/400)) ([2ac838a](https://github.com/Daily-Nerd/Scar/commit/2ac838a134eebc1c801eb412b64d5143fd5b819d))


### Documentation

* **skill:** name the lint error and the [\\] form for a literal backslash ([#406](https://github.com/Daily-Nerd/Scar/issues/406)) ([506dd84](https://github.com/Daily-Nerd/Scar/commit/506dd84f976b80e6438488899a79706cdba730d5)), closes [#404](https://github.com/Daily-Nerd/Scar/issues/404)

## [0.29.0](https://github.com/Daily-Nerd/Scar/compare/v0.28.0...v0.29.0) (2026-11-18)


### Features

* **lint:** --verify-promotion checks each active scar's promotion act ([#387](https://github.com/Daily-Nerd/Scar/issues/387)) ([ce1f3ba](https://github.com/Daily-Nerd/Scar/commit/ce1f3ba46c5f9ad15428590395b23f4a40457555))
* **promote:** record the source candidate as promoted_from ([#390](https://github.com/Daily-Nerd/Scar/issues/390)) ([c1e337e](https://github.com/Daily-Nerd/Scar/commit/c1e337eefc01a0e9be8ed92a36b6c67b13bf70e5))
* **promote:** sign each promotion with the presence signer when the config names an org ([#393](https://github.com/Daily-Nerd/Scar/issues/393)) ([92ebd72](https://github.com/Daily-Nerd/Scar/commit/92ebd72c7368eeff838e3b86cf6fbf7d623ecc20))
* **record:** one function builds the bytes of a promoted scar ([#384](https://github.com/Daily-Nerd/Scar/issues/384)) ([e73caf0](https://github.com/Daily-Nerd/Scar/commit/e73caf0636e83e026b121c329da5274b788ea2d4)), closes [#382](https://github.com/Daily-Nerd/Scar/issues/382)


### Bug Fixes

* **authors:** record the drafting runtime, refuse placeholders and role words ([#391](https://github.com/Daily-Nerd/Scar/issues/391)) ([55dae17](https://github.com/Daily-Nerd/Scar/commit/55dae17ee987cc28f364d48fbb9a0b29354a9cbf))
* **model:** every frontmatter scalar drops its YAML quotes ([#385](https://github.com/Daily-Nerd/Scar/issues/385)) ([5fc62fc](https://github.com/Daily-Nerd/Scar/commit/5fc62fc7fcc65baef5c0e251e896574d744ebfa5))
* **promote:** accept the candidate path however it is typed ([#396](https://github.com/Daily-Nerd/Scar/issues/396)) ([474bcf3](https://github.com/Daily-Nerd/Scar/commit/474bcf3c15a81c37a548b90eeefc065894fd4a82)), closes [#394](https://github.com/Daily-Nerd/Scar/issues/394)
* **store:** one lifecycle table gates promote and transition ([#378](https://github.com/Daily-Nerd/Scar/issues/378)) ([8773a6b](https://github.com/Daily-Nerd/Scar/commit/8773a6b85706815281f2bd5f7a3e19507c2dc304)), closes [#377](https://github.com/Daily-Nerd/Scar/issues/377)

## [0.28.0](https://github.com/Daily-Nerd/Scar/compare/v0.27.3...v0.28.0) (2026-11-07)


### Features

* **stats:** compute the compliance result natively ([#374](https://github.com/Daily-Nerd/Scar/issues/374)) ([131a640](https://github.com/Daily-Nerd/Scar/commit/131a6400da7770d2a319155e2f0364c60260e3d1))

## [0.27.3](https://github.com/Daily-Nerd/Scar/compare/v0.27.2...v0.27.3) (2026-11-07)


### Bug Fixes

* **store:** one owner creates candidates/ and init keeps it in git ([#371](https://github.com/Daily-Nerd/Scar/issues/371)) ([67ed3ae](https://github.com/Daily-Nerd/Scar/commit/67ed3aec8c0be8b0a4e8d1248cc95914ff560c95))

## [0.27.2](https://github.com/Daily-Nerd/Scar/compare/v0.27.1...v0.27.2) (2026-11-07)


### Bug Fixes

* **lint:** render scar text in the review queue as inert code spans ([#363](https://github.com/Daily-Nerd/Scar/issues/363)) ([8e6588d](https://github.com/Daily-Nerd/Scar/commit/8e6588da3bf667d4f17347ddbefe0349d59f6c82))
* **store:** keep word separators and transliterate accents in slugify ([3d5579a](https://github.com/Daily-Nerd/Scar/commit/3d5579a3e2c0ebabc256b1b168e91c62046ddc8a))
* **store:** keep word separators and transliterate accents in slugify ([134463e](https://github.com/Daily-Nerd/Scar/commit/134463e2252733704875a739baa3a13d81a9a279))

## [0.27.1](https://github.com/Daily-Nerd/Scar/compare/v0.27.0...v0.27.1) (2026-11-07)


### Bug Fixes

* **lint:** list scars with lint errors in the review queue and sync before failing ([#360](https://github.com/Daily-Nerd/Scar/issues/360)) ([cc23232](https://github.com/Daily-Nerd/Scar/commit/cc23232194e1e1b7daa319a5b73a35e4eba8c801))

## [0.27.0](https://github.com/Daily-Nerd/Scar/compare/v0.26.0...v0.27.0) (2026-11-06)


### Features

* **lint:** rolling review queue from scar lint (--review-queue) ([#357](https://github.com/Daily-Nerd/Scar/issues/357)) ([8136513](https://github.com/Daily-Nerd/Scar/commit/8136513ef1c7cbba2ac2d7e1b4f0b68baf6544c0))

## [0.26.0](https://github.com/Daily-Nerd/Scar/compare/v0.25.1...v0.26.0) (2026-11-06)


### Features

* **firing-log:** capture bounded violation evidence at match time ([#349](https://github.com/Daily-Nerd/Scar/issues/349)) ([9789b37](https://github.com/Daily-Nerd/Scar/commit/9789b370d78e3590abed69bee249db42e0baa2b0))
* **lint:** opt-in --fail-partial-rot gate ([#355](https://github.com/Daily-Nerd/Scar/issues/355)) ([aa0346b](https://github.com/Daily-Nerd/Scar/commit/aa0346b3ed18f9968df27619d53b9bf766f5d344)), closes [#353](https://github.com/Daily-Nerd/Scar/issues/353)


### Bug Fixes

* **promote:** derive the active filename from one shared slug normaliser ([#356](https://github.com/Daily-Nerd/Scar/issues/356)) ([04e8def](https://github.com/Daily-Nerd/Scar/commit/04e8defd70b59f135e6cf0a0d3c90ba99efa9805)), closes [#352](https://github.com/Daily-Nerd/Scar/issues/352)

## [0.25.1](https://github.com/Daily-Nerd/Scar/compare/v0.25.0...v0.25.1) (2026-10-07)


### Bug Fixes

* **lint:** name a flow-style anchors list as the cause, and list the four anchor kinds in the unsupported-kind warning ([#344](https://github.com/Daily-Nerd/Scar/issues/344)) ([#346](https://github.com/Daily-Nerd/Scar/issues/346)) ([03c632c](https://github.com/Daily-Nerd/Scar/commit/03c632cf1e92415d2c3e052deaf34194e4d311de))
* **orphan:** report a dead symbol anchor as partial rot when another anchor is still live ([#345](https://github.com/Daily-Nerd/Scar/issues/345)) ([4d26d61](https://github.com/Daily-Nerd/Scar/commit/4d26d6120e7b46b3c273a23c6b827a22d2833cab)), closes [#343](https://github.com/Daily-Nerd/Scar/issues/343)

## [0.25.0](https://github.com/Daily-Nerd/Scar/compare/v0.24.0...v0.25.0) (2026-10-06)


### Features

* **firing-log:** record which anchor kinds matched each scar ([#335](https://github.com/Daily-Nerd/Scar/issues/335)) ([#339](https://github.com/Daily-Nerd/Scar/issues/339)) ([aa6b719](https://github.com/Daily-Nerd/Scar/commit/aa6b719089d504fce045052598e8d93ef1832fd7))
* **lint:** warn on a violation that cannot arm, dead candidate anchors, and broad patterns ([#325](https://github.com/Daily-Nerd/Scar/issues/325)) ([#328](https://github.com/Daily-Nerd/Scar/issues/328)) ([b3b3224](https://github.com/Daily-Nerd/Scar/commit/b3b3224c31a6b29f9d253290dd0e7bf99e1e7e56))
* **render:** header names the pre-cap total when the cap cut scars ([#322](https://github.com/Daily-Nerd/Scar/issues/322)) ([fc3754b](https://github.com/Daily-Nerd/Scar/commit/fc3754beef137d1d51bf0079d8172765a0277c73))
* **sweep:** run every armed violation over the whole tree and report live hits ([#326](https://github.com/Daily-Nerd/Scar/issues/326)) ([#329](https://github.com/Daily-Nerd/Scar/issues/329)) ([ecbd159](https://github.com/Daily-Nerd/Scar/commit/ecbd1597db6536d801a05c80a69fa1bd3e945ccc))


### Bug Fixes

* **lint:** report duplicate scar ids, and stop the matcher dropping one ([#327](https://github.com/Daily-Nerd/Scar/issues/327)) ([210f4c7](https://github.com/Daily-Nerd/Scar/commit/210f4c77197fa603d8659f9717ef8350277fc6f8))
* **match:** symbol anchor is a content signal only when the edit mentions the symbol ([#338](https://github.com/Daily-Nerd/Scar/issues/338)) ([0a1aac6](https://github.com/Daily-Nerd/Scar/commit/0a1aac63c8118fb3701c56fd6a9c03de08fe3581))
* **orphan:** count symbol anchors in orphan detection and report one that no longer resolves ([#337](https://github.com/Daily-Nerd/Scar/issues/337)) ([#342](https://github.com/Daily-Nerd/Scar/issues/342)) ([321f9de](https://github.com/Daily-Nerd/Scar/commit/321f9de04f18630d6354ee6cd204b0dba67f0bda))


### Documentation

* **anchors:** say path anchors are prefixes, and teach the skill when to use symbol anchors ([#340](https://github.com/Daily-Nerd/Scar/issues/340)) ([7babb9f](https://github.com/Daily-Nerd/Scar/commit/7babb9face9116f9dfa5884a14cefdeb6b9bee90))

## [0.24.0](https://github.com/Daily-Nerd/Scar/compare/v0.23.0...v0.24.0) (2026-09-08)


### Features

* **firing-log:** one shared validated reader for the firing log ([#313](https://github.com/Daily-Nerd/Scar/issues/313)) ([d316922](https://github.com/Daily-Nerd/Scar/commit/d31692205715e63380b8ac104643de4ceac0338d))
* **skill:** install the authoring skill to every detected host ([#320](https://github.com/Daily-Nerd/Scar/issues/320)) ([1d9c985](https://github.com/Daily-Nerd/Scar/commit/1d9c985e3e5815ba67d222defa86d549886c7e94))


### Bug Fixes

* **promote:** record whether a promotion happened at a terminal ([#315](https://github.com/Daily-Nerd/Scar/issues/315)) ([f28e8eb](https://github.com/Daily-Nerd/Scar/commit/f28e8eb90a5fb3161aa40565dbfb218d1b9b4160)), closes [#308](https://github.com/Daily-Nerd/Scar/issues/308)

## [0.23.0](https://github.com/Daily-Nerd/Scar/compare/v0.22.0...v0.23.0) (2026-09-03)


### ⚠ BREAKING CHANGES

* **install:** with no --runtime, no terminal, and more than one detected host, scar hook install and scar skill install write nothing and print the commands to run instead of installing Claude Code by default.

### Features

* **install:** detect installed hosts and the channel that already serves each ([#304](https://github.com/Daily-Nerd/Scar/issues/304)) ([180cf6f](https://github.com/Daily-Nerd/Scar/commit/180cf6f53ab671e6fb9ce6636fe718aabead1c7c))

## [0.22.0](https://github.com/Daily-Nerd/Scar/compare/v0.21.0...v0.22.0) (2026-09-03)


### Features

* **lint:** escalate a chronically-firing scar into an explicit review flag ([#276](https://github.com/Daily-Nerd/Scar/issues/276)) ([e26884b](https://github.com/Daily-Nerd/Scar/commit/e26884b0b01938420c137673e1c9e01eb4c6dc63))
* **promote:** record whether promoted_by was typed or read from git config ([#298](https://github.com/Daily-Nerd/Scar/issues/298)) ([bcdc4d7](https://github.com/Daily-Nerd/Scar/commit/bcdc4d7b6d82c5d1b9b38365648f23ed45050064))
* **reanchor:** record an applied rewrite as an evidence note on the scar ([#299](https://github.com/Daily-Nerd/Scar/issues/299)) ([2aa1d12](https://github.com/Daily-Nerd/Scar/commit/2aa1d12230e7c8b379dcd967a780e0c2cf4a3b2e))
* **stats:** record blocking capability on the firing row ([#281](https://github.com/Daily-Nerd/Scar/issues/281)) ([a341b48](https://github.com/Daily-Nerd/Scar/commit/a341b48eb365bd8522175570f72b767af1b50c37))
* **stats:** record context size on the firing row ([#283](https://github.com/Daily-Nerd/Scar/issues/283)) ([99ba9c3](https://github.com/Daily-Nerd/Scar/commit/99ba9c3e8e63aa64ed2c925cba4b4a59895139e0))
* **stats:** record the match census before top_k truncates it ([#289](https://github.com/Daily-Nerd/Scar/issues/289)) ([715e42c](https://github.com/Daily-Nerd/Scar/commit/715e42c4f73f512b80854f6d68152c5108256246))


### Bug Fixes

* **hooks:** Codex and Windsurf posttool record a clean verdict too ([#297](https://github.com/Daily-Nerd/Scar/issues/297)) ([823af3c](https://github.com/Daily-Nerd/Scar/commit/823af3c8e463d6ee89990de0f0fe8606e5dde86f)), closes [#293](https://github.com/Daily-Nerd/Scar/issues/293)
* **promote:** record who vouched in its own field, not inside authors ([#290](https://github.com/Daily-Nerd/Scar/issues/290)) ([d1e649a](https://github.com/Daily-Nerd/Scar/commit/d1e649a03ef7a76349da48f7772ee4755c332009)), closes [#287](https://github.com/Daily-Nerd/Scar/issues/287)
* **stats:** make a dead posttool hook distinguishable from compliance ([#280](https://github.com/Daily-Nerd/Scar/issues/280)) ([13f0b6a](https://github.com/Daily-Nerd/Scar/commit/13f0b6ae255dfb1e89f0f61296f4f25d5890acda))
* **stats:** record why a scar was demoted, not just that it was ([#288](https://github.com/Daily-Nerd/Scar/issues/288)) ([d6dafba](https://github.com/Daily-Nerd/Scar/commit/d6dafbab8ed389815e28535fdc929cd906f657ef)), closes [#284](https://github.com/Daily-Nerd/Scar/issues/284)
* **stats:** stop counting a command firing as an observed edit ([#300](https://github.com/Daily-Nerd/Scar/issues/300)) ([7abeeed](https://github.com/Daily-Nerd/Scar/commit/7abeeedba8b43634c6d4ccfafbf7eac7fd173269)), closes [#294](https://github.com/Daily-Nerd/Scar/issues/294)


### Documentation

* **format:** update the stale veritrail link to vitni ([#269](https://github.com/Daily-Nerd/Scar/issues/269)) ([a842449](https://github.com/Daily-Nerd/Scar/commit/a842449ca0d2eb2fde9310dcef244c299316a84f)), closes [#268](https://github.com/Daily-Nerd/Scar/issues/268)
* **stats:** state that the armed-window number needs git archaeology ([#291](https://github.com/Daily-Nerd/Scar/issues/291)) ([4097081](https://github.com/Daily-Nerd/Scar/commit/4097081b40fa56bcb255dbda8bdf03f8ac0ab203)), closes [#285](https://github.com/Daily-Nerd/Scar/issues/285)

## [0.21.0](https://github.com/Daily-Nerd/Scar/compare/v0.20.0...v0.21.0) (2026-08-29)


### Features

* **stats:** add --since/--until so a window is a first-class operation ([#263](https://github.com/Daily-Nerd/Scar/issues/263)) ([f1b262b](https://github.com/Daily-Nerd/Scar/commit/f1b262b600394d206022ce7f129a168f518254e1)), closes [#258](https://github.com/Daily-Nerd/Scar/issues/258)
* **stats:** record which fired scars were violation-armed ([#267](https://github.com/Daily-Nerd/Scar/issues/267)) ([206d6af](https://github.com/Daily-Nerd/Scar/commit/206d6afff0094b72ec01ff004a274442738617d0)), closes [#266](https://github.com/Daily-Nerd/Scar/issues/266)


### Bug Fixes

* **codex:** let the duplicate-channel warning be silenced ([#253](https://github.com/Daily-Nerd/Scar/issues/253)) ([e060656](https://github.com/Daily-Nerd/Scar/commit/e06065631f9fd3054d7d86d1a528d464a15af432)), closes [#252](https://github.com/Daily-Nerd/Scar/issues/252)
* **match:** scan whole file bodies for pattern liveness ([#262](https://github.com/Daily-Nerd/Scar/issues/262)) ([fe177ca](https://github.com/Daily-Nerd/Scar/commit/fe177ca55bd05dc69a9a486b89bb8dca0e24e514)), closes [#259](https://github.com/Daily-Nerd/Scar/issues/259)
* **stats:** report the applied window in the --all-repos payload ([#265](https://github.com/Daily-Nerd/Scar/issues/265)) ([b0e8c1f](https://github.com/Daily-Nerd/Scar/commit/b0e8c1f4a138b2c8847acdd1e7ba8c09269a4069)), closes [#264](https://github.com/Daily-Nerd/Scar/issues/264)


### Documentation

* **spec:** publish a stability contract for the nine --json payloads ([#257](https://github.com/Daily-Nerd/Scar/issues/257)) ([c3e5c1b](https://github.com/Daily-Nerd/Scar/commit/c3e5c1b94060fc551aaece7ad98085464b9603d7)), closes [#255](https://github.com/Daily-Nerd/Scar/issues/255)

## [0.20.0](https://github.com/Daily-Nerd/Scar/compare/v0.19.0...v0.20.0) (2026-08-28)


### Features

* **hooks:** add native Codex push runtime ([#244](https://github.com/Daily-Nerd/Scar/issues/244)) ([c1fc929](https://github.com/Daily-Nerd/Scar/commit/c1fc929516caf1c0a82b5f3d466486f2e15d3530)), closes [#243](https://github.com/Daily-Nerd/Scar/issues/243)
* **hooks:** install Codex hooks into ~/.codex/hooks.json ([#247](https://github.com/Daily-Nerd/Scar/issues/247)) ([46fe470](https://github.com/Daily-Nerd/Scar/commit/46fe4705b50b60180070632c162f7f8c0ee77bb3))


### Bug Fixes

* **codex:** collapse duplicate firings and warn on two live hook channels ([#251](https://github.com/Daily-Nerd/Scar/issues/251)) ([efe7e37](https://github.com/Daily-Nerd/Scar/commit/efe7e37cf6dcf555edbb178027aa8914a92971a2)), closes [#250](https://github.com/Daily-Nerd/Scar/issues/250)

## [0.19.0](https://github.com/Daily-Nerd/Scar/compare/v0.18.0...v0.19.0) (2026-08-28)


### Features

* **model:** revives_if — an archived scar names its resurrection condition ([#224](https://github.com/Daily-Nerd/Scar/issues/224)) ([1bb438f](https://github.com/Daily-Nerd/Scar/commit/1bb438f3bd6bb9b3ecf8c426743dcf2d25c55ed5)), closes [#205](https://github.com/Daily-Nerd/Scar/issues/205)
* **stats:** detect a disconnected instrument ([#240](https://github.com/Daily-Nerd/Scar/issues/240)) ([79da8e5](https://github.com/Daily-Nerd/Scar/commit/79da8e5f10f0b00fab26f44ce7df6c491b3684ce)), closes [#237](https://github.com/Daily-Nerd/Scar/issues/237)
* **stats:** earn the retrieval denominator behind an opt-in flag ([#235](https://github.com/Daily-Nerd/Scar/issues/235)) ([b02bc8f](https://github.com/Daily-Nerd/Scar/commit/b02bc8f7b945528a492ce4f1d2c5a72ac36a8480)), closes [#217](https://github.com/Daily-Nerd/Scar/issues/217)


### Bug Fixes

* **ci:** sync uv.lock on release and let --locked catch the drift ([#222](https://github.com/Daily-Nerd/Scar/issues/222)) ([e000d77](https://github.com/Daily-Nerd/Scar/commit/e000d773d2f7e22e2b6ee07b29ef7afaee29258b)), closes [#220](https://github.com/Daily-Nerd/Scar/issues/220)
* **installer:** scope hook ownership to the kind, not the event ([#238](https://github.com/Daily-Nerd/Scar/issues/238)) ([87b9c53](https://github.com/Daily-Nerd/Scar/commit/87b9c535d11ba3a39f6cffba2659aab792565f50))
* **stats:** one stage block, rendered by every surface ([#233](https://github.com/Daily-Nerd/Scar/issues/233)) ([de02850](https://github.com/Daily-Nerd/Scar/commit/de028500ec57e6218d49e2444a5df74a27df4fd8)), closes [#227](https://github.com/Daily-Nerd/Scar/issues/227)
* **stats:** render the measurement stages in the Rich output too ([#226](https://github.com/Daily-Nerd/Scar/issues/226)) ([1fba7c2](https://github.com/Daily-Nerd/Scar/commit/1fba7c2dbc63d551ef7609448d98bc3d2601e06a)), closes [#225](https://github.com/Daily-Nerd/Scar/issues/225)


### Documentation

* **ci:** correct the release.yml claim about the run-approval gate ([#234](https://github.com/Daily-Nerd/Scar/issues/234)) ([f73de3c](https://github.com/Daily-Nerd/Scar/commit/f73de3cb790c45aebdef9cc3d8d9ad5a71bf27b4)), closes [#223](https://github.com/Daily-Nerd/Scar/issues/223)
* **skill:** state the real escaping mechanism — values reach the matcher verbatim ([#218](https://github.com/Daily-Nerd/Scar/issues/218)) ([92de859](https://github.com/Daily-Nerd/Scar/commit/92de859ac72d9a91aea28b3f5385012f1f1c2c1e)), closes [#216](https://github.com/Daily-Nerd/Scar/issues/216)

## [0.18.0](https://github.com/Daily-Nerd/Scar/compare/v0.17.0...v0.18.0) (2026-08-27)


### Features

* **stats:** split measurement into retrieval vs enforcement metrics ([#214](https://github.com/Daily-Nerd/Scar/issues/214)) ([7543aff](https://github.com/Daily-Nerd/Scar/commit/7543aff26505a0e04dc7aadefb2e85f92509a68b))


### Bug Fixes

* **lint:** detect a dead branch inside an alternation pattern anchor ([#215](https://github.com/Daily-Nerd/Scar/issues/215)) ([60ef296](https://github.com/Daily-Nerd/Scar/commit/60ef2968f806dd15dfd5231c4486c615920a7603))
* **lint:** error when the status field is omitted entirely ([#199](https://github.com/Daily-Nerd/Scar/issues/199)) ([#211](https://github.com/Daily-Nerd/Scar/issues/211)) ([6b0b994](https://github.com/Daily-Nerd/Scar/commit/6b0b9946f0694f0b2f19202adb32845772f7206d))
* Violation regex with embedded double quotes survives round-trip ([#201](https://github.com/Daily-Nerd/Scar/issues/201)) ([aecfd2d](https://github.com/Daily-Nerd/Scar/commit/aecfd2dacea232b13a6cf58313e5b7586db73d33))

## [0.17.0](https://github.com/Daily-Nerd/Scar/compare/v0.16.2...v0.17.0) (2026-08-15)


### Features

* **agents:** Windsurf/Cascade hooks — block-once scar injection ([#198](https://github.com/Daily-Nerd/Scar/issues/198)) ([164f6d3](https://github.com/Daily-Nerd/Scar/commit/164f6d3b9155c1e8a408ef818d2bd94ffa9990b0))
* **anchors:** command anchors — fire scars on shell command execution ([#175](https://github.com/Daily-Nerd/Scar/issues/175)) ([#177](https://github.com/Daily-Nerd/Scar/issues/177)) ([8b378b7](https://github.com/Daily-Nerd/Scar/commit/8b378b7c6b14e31cda8265514aaa18d9be8ad76e))
* **cli:** scar brief --compact — paste-ready scar block for sub-agent launch prompts ([#176](https://github.com/Daily-Nerd/Scar/issues/176)) ([#178](https://github.com/Daily-Nerd/Scar/issues/178)) ([aad9a86](https://github.com/Daily-Nerd/Scar/commit/aad9a86f5128ab9a82232aa5e53f35d48f13ebe3))
* **docs:** documentation site — methodology, quickstart, concepts, agents, llms.txt ([#171](https://github.com/Daily-Nerd/Scar/issues/171)) ([1fc2610](https://github.com/Daily-Nerd/Scar/commit/1fc26108100f8a9f89cbd2b1d575e780a12a10d2))
* **lint:** warn on over-broad path anchors — report coverage of tracked files ([#193](https://github.com/Daily-Nerd/Scar/issues/193)) ([60f03de](https://github.com/Daily-Nerd/Scar/commit/60f03de5cbb855fd3b1f41a0162699364d40b5fb))


### Bug Fixes

* **gitignore:** add .scar/candidates/fp-log.txt to ignore list; remove obsolete fp-log.txt file ([#208](https://github.com/Daily-Nerd/Scar/issues/208)) ([eeb1e35](https://github.com/Daily-Nerd/Scar/commit/eeb1e35beac9fb539113953d0a3f1280dabf287f))
* **harvest:** count oscillations non-overlapping, as the comment always claimed ([#188](https://github.com/Daily-Nerd/Scar/issues/188)) ([#194](https://github.com/Daily-Nerd/Scar/issues/194)) ([d9dbdd3](https://github.com/Daily-Nerd/Scar/commit/d9dbdd32e43b8d9901986264d68ededf1d68236b))
* **lint:** ReDoS gate catches nested groups at depth and overlapping alternations ([#191](https://github.com/Daily-Nerd/Scar/issues/191)) ([0166eaf](https://github.com/Daily-Nerd/Scar/commit/0166eafa29889a35861496361a7878b1f6aa551a)), closes [#184](https://github.com/Daily-Nerd/Scar/issues/184)
* **match:** tier before truncating — content-signal matches never lose top-k slots ([#185](https://github.com/Daily-Nerd/Scar/issues/185)) ([#192](https://github.com/Daily-Nerd/Scar/issues/192)) ([ad34b7e](https://github.com/Daily-Nerd/Scar/commit/ad34b7ecb8396231f7af6c76fb488f758dd78735))
* **model:** unquote matched wrapper pair for pattern/command/condition ([#202](https://github.com/Daily-Nerd/Scar/issues/202)) ([#204](https://github.com/Daily-Nerd/Scar/issues/204)) ([553ef99](https://github.com/Daily-Nerd/Scar/commit/553ef99bcd45fa14527e0e031ad80877bf2bb64a))
* **promote:** case-insensitive reviewer dedup + author-drift lint ([#182](https://github.com/Daily-Nerd/Scar/issues/182)) ([#183](https://github.com/Daily-Nerd/Scar/issues/183)) ([9a4ae78](https://github.com/Daily-Nerd/Scar/commit/9a4ae7854d0b00f3f545fe664d290dae4e2bab80))
* **symbols:** refuse ambiguous bare anchors; fold leaf tokens into fingerprints ([#187](https://github.com/Daily-Nerd/Scar/issues/187)) ([#196](https://github.com/Daily-Nerd/Scar/issues/196)) ([eec8f7b](https://github.com/Daily-Nerd/Scar/commit/eec8f7bec64e71cb54ab5e3ead1305d3b8e9b9ed))


### Performance Improvements

* **hooks:** one directory parse per hook, cached tree-sitter parse, node-direct fingerprints ([#186](https://github.com/Daily-Nerd/Scar/issues/186)) ([#195](https://github.com/Daily-Nerd/Scar/issues/195)) ([3ba38ab](https://github.com/Daily-Nerd/Scar/commit/3ba38aba03eba018e44cbb57afa09a3288eddaa3))


### Documentation

* **readme:** slim README to pitch, install, and docs-site links ([#174](https://github.com/Daily-Nerd/Scar/issues/174)) ([4820ad3](https://github.com/Daily-Nerd/Scar/commit/4820ad361f6acd8c368298d7daac80804bf4e36f))

## [0.16.2](https://github.com/Daily-Nerd/Scar/compare/v0.16.1...v0.16.2) (2026-07-30)


### Bug Fixes

* **harvest:** sanitize candidate titles and slugs, warn on leakage ([#159](https://github.com/Daily-Nerd/Scar/issues/159)) ([#160](https://github.com/Daily-Nerd/Scar/issues/160)) ([15a7714](https://github.com/Daily-Nerd/Scar/commit/15a771435122ff63761ac3788a86c5dcb9dda41f))
* **mcp:** newline-delimited JSON stdio framing per MCP spec ([#167](https://github.com/Daily-Nerd/Scar/issues/167)) ([e56544a](https://github.com/Daily-Nerd/Scar/commit/e56544affecc9c8888b30d58619a431784b87191)), closes [#162](https://github.com/Daily-Nerd/Scar/issues/162)


### Documentation

* drop the MCP experimental marking — [#162](https://github.com/Daily-Nerd/Scar/issues/162) transport fix shipped ([#169](https://github.com/Daily-Nerd/Scar/issues/169)) ([c6d33d6](https://github.com/Daily-Nerd/Scar/commit/c6d33d6aa9f1e5a4af4b19c61f72f677c0505e5f)), closes [#168](https://github.com/Daily-Nerd/Scar/issues/168)
* **skill:** adopt the recurrence heuristic as the scar qualification one-liner ([#166](https://github.com/Daily-Nerd/Scar/issues/166)) ([06607c2](https://github.com/Daily-Nerd/Scar/commit/06607c26a87f318296fb851588e82468d7a4294a)), closes [#165](https://github.com/Daily-Nerd/Scar/issues/165)
* truth-sync README/SPEC/SCAR-FORMAT/ROADMAP/AGENTS with shipped behavior ([#164](https://github.com/Daily-Nerd/Scar/issues/164)) ([03e9986](https://github.com/Daily-Nerd/Scar/commit/03e9986ea1fb2d1c8937e492e2cec18e20f90ceb)), closes [#163](https://github.com/Daily-Nerd/Scar/issues/163)

## [0.16.1](https://github.com/Daily-Nerd/Scar/compare/v0.16.0...v0.16.1) (2026-07-04)


### Bug Fixes

* **orphan:** scan full content for liveness; hint violation: for reintroduction guards ([#157](https://github.com/Daily-Nerd/Scar/issues/157)) ([757a1d1](https://github.com/Daily-Nerd/Scar/commit/757a1d1374922a7a83ec8546da88ecafd97470be))

## [0.16.0](https://github.com/Daily-Nerd/Scar/compare/v0.15.1...v0.16.0) (2026-07-04)


### Features

* **cli:** rich rendering for promote, harvest, agent doctor, and init ([#155](https://github.com/Daily-Nerd/Scar/issues/155)) ([02abf94](https://github.com/Daily-Nerd/Scar/commit/02abf94e3a01d0cc722dbf3b3039b27f033f93ad)), closes [#154](https://github.com/Daily-Nerd/Scar/issues/154)


### Documentation

* **skill:** teach the violation: tripwire in scar-authoring SKILL.md ([#152](https://github.com/Daily-Nerd/Scar/issues/152)) ([678721a](https://github.com/Daily-Nerd/Scar/commit/678721a5332ccea268ba5eabec0b37c16cae0d8d)), closes [#151](https://github.com/Daily-Nerd/Scar/issues/151)

## [0.15.1](https://github.com/Daily-Nerd/Scar/compare/v0.15.0...v0.15.1) (2026-07-04)


### Bug Fixes

* **match:** never count a scar's own file as a violation target ([#149](https://github.com/Daily-Nerd/Scar/issues/149)) ([f9c3b72](https://github.com/Daily-Nerd/Scar/commit/f9c3b728fbef8596e486980453cf92274eee545c))

## [0.15.0](https://github.com/Daily-Nerd/Scar/compare/v0.14.0...v0.15.0) (2026-07-03)


### Features

* **harvest:** --write N renders top candidates as reviewable drafts ([#139](https://github.com/Daily-Nerd/Scar/issues/139)) ([1cd495d](https://github.com/Daily-Nerd/Scar/commit/1cd495d0efb39119a823017bb3b883d6e1526eae))
* **init:** guided first-run — harvest on-ramp and hook install pointers ([#143](https://github.com/Daily-Nerd/Scar/issues/143)) ([753f701](https://github.com/Daily-Nerd/Scar/commit/753f701d47cb9d66f4238e8a69244cb9cc5b7ec9))
* **init:** seed a worked-example candidate on fresh init ([#147](https://github.com/Daily-Nerd/Scar/issues/147)) ([1e75061](https://github.com/Daily-Nerd/Scar/commit/1e750618b188d4f061d4febf77cf7fefa747b42d))


### Bug Fixes

* **parser:** strip inline comments from evidence values ([#145](https://github.com/Daily-Nerd/Scar/issues/145)) ([6ccd2c2](https://github.com/Daily-Nerd/Scar/commit/6ccd2c2ffaca631431044c38566ff32b48a38ff8))

## [0.14.0](https://github.com/Daily-Nerd/Scar/compare/v0.13.0...v0.14.0) (2026-07-03)


### Features

* **cli:** promote --reviewer falls back to git user.name ([#134](https://github.com/Daily-Nerd/Scar/issues/134)) ([c1c858e](https://github.com/Daily-Nerd/Scar/commit/c1c858e055e68addda06d42164b8c6e12b919b40)), closes [#133](https://github.com/Daily-Nerd/Scar/issues/133)


### Bug Fixes

* **stats:** scope firing counts to the current repo ([#137](https://github.com/Daily-Nerd/Scar/issues/137)) ([#138](https://github.com/Daily-Nerd/Scar/issues/138)) ([6bc8d37](https://github.com/Daily-Nerd/Scar/commit/6bc8d373c05821b6d6051866ce1c3643bb66f2e7))

## [0.13.0](https://github.com/Daily-Nerd/Scar/compare/v0.12.0...v0.13.0) (2026-07-02)


### Features

* precision engine — tiered rendering, repetition collapse, over-broad advisory ([#122](https://github.com/Daily-Nerd/Scar/issues/122)) ([df0e900](https://github.com/Daily-Nerd/Scar/commit/df0e900a730f01960df6ac470c454197613505d7))
* violation field — post-edit compliance tripwire ([#127](https://github.com/Daily-Nerd/Scar/issues/127)) ([8d1223f](https://github.com/Daily-Nerd/Scar/commit/8d1223fba0cd8818b2009c3df5b268874ca14d62))


### Bug Fixes

* **gc:** --max-firings 0 now actually empties the firing log ([#125](https://github.com/Daily-Nerd/Scar/issues/125)) ([66a72be](https://github.com/Daily-Nerd/Scar/commit/66a72be2abbb43f59f7f3dbca1965e37ceb8796e))

## [0.12.0](https://github.com/Daily-Nerd/Scar/compare/v0.11.0...v0.12.0) (2026-07-02)


### Features

* credibility batch — check gate, firing observability, label leak fix ([#107](https://github.com/Daily-Nerd/Scar/issues/107)) ([b50518c](https://github.com/Daily-Nerd/Scar/commit/b50518cec84d98680825de3254cd10b6dbb38644)), closes [#106](https://github.com/Daily-Nerd/Scar/issues/106)
* distribution batch — pre-commit hooks, GitHub Action, plugin PATH resolution ([#114](https://github.com/Daily-Nerd/Scar/issues/114)) ([a6a4128](https://github.com/Daily-Nerd/Scar/commit/a6a4128fe5e7dfd7164ff339ffae519db4c535f3))
* follow git renames for dead path anchors + scar orphan --fix-renames ([#110](https://github.com/Daily-Nerd/Scar/issues/110)) ([478afb3](https://github.com/Daily-Nerd/Scar/commit/478afb3e5d58e8d56919332d56b9875a2f8d20e9))
* scar draft-check — universal git-native authoring trigger for any agent ([#118](https://github.com/Daily-Nerd/Scar/issues/118)) ([462ecb5](https://github.com/Daily-Nerd/Scar/commit/462ecb5df288c69aaa106ab1d626a3959e85aa42))
* scar gc — prune machine state, report repo hygiene read-only ([#116](https://github.com/Daily-Nerd/Scar/issues/116)) ([0eef648](https://github.com/Daily-Nerd/Scar/commit/0eef648d6ac4064587b1268610c902aa9926deed))
* scar reanchor — propose and apply new anchors for orphaned/partial-rot scars ([#112](https://github.com/Daily-Nerd/Scar/issues/112)) ([0959aee](https://github.com/Daily-Nerd/Scar/commit/0959aee55cf6cc75882d0c5a828d2fac571cf40c)), closes [#111](https://github.com/Daily-Nerd/Scar/issues/111)

## [0.11.0](https://github.com/Daily-Nerd/Scar/compare/v0.10.0...v0.11.0) (2026-07-01)


### Features

* **anchors:** re-measure anchor survival on the shipped mechanism (Phase 4) ([#102](https://github.com/Daily-Nerd/Scar/issues/102)) ([ae6c327](https://github.com/Daily-Nerd/Scar/commit/ae6c3279ea1fbe482bc202c664abb519aa3b7727))
* **harvest:** exclude lockfile basenames from comment-archaeology scan ([#87](https://github.com/Daily-Nerd/Scar/issues/87)) ([#104](https://github.com/Daily-Nerd/Scar/issues/104)) ([e30c002](https://github.com/Daily-Nerd/Scar/commit/e30c0029ff4aad95a219c668ce44e6bea1296906))


### Documentation

* **spec:** cut confidence dynamics from §5, document static weight ([#95](https://github.com/Daily-Nerd/Scar/issues/95)) ([#105](https://github.com/Daily-Nerd/Scar/issues/105)) ([96efe5f](https://github.com/Daily-Nerd/Scar/commit/96efe5fb583657a79ff3bf825351d97afe1802d5))

## [0.10.0](https://github.com/Daily-Nerd/Scar/compare/v0.9.0...v0.10.0) (2026-07-01)


### Features

* **anchors:** symbol-drift advisory (Phase 3) ([#100](https://github.com/Daily-Nerd/Scar/issues/100)) ([e384d23](https://github.com/Daily-Nerd/Scar/commit/e384d23f4105f778f2a01fbe711f148abe466aca))
* **anchors:** tree-sitter symbol anchors (Phases 1+2) ([#98](https://github.com/Daily-Nerd/Scar/issues/98)) ([f2c7a4e](https://github.com/Daily-Nerd/Scar/commit/f2c7a4eb5d463b80d94a705ea4d38366100fed4d))


### Bug Fixes

* correctness batch — 7 audit-verified bugs ([#93](https://github.com/Daily-Nerd/Scar/issues/93)) ([df0b6d7](https://github.com/Daily-Nerd/Scar/commit/df0b6d79fbd289e22ca6fedea634d347a0bf6423)), closes [#91](https://github.com/Daily-Nerd/Scar/issues/91)
* **match:** reject ReDoS-prone pattern anchors at the lint gate ([#89](https://github.com/Daily-Nerd/Scar/issues/89)) ([7c10fde](https://github.com/Daily-Nerd/Scar/commit/7c10fde191901ac531a0888f6c7dedf3f4d56364)), closes [#88](https://github.com/Daily-Nerd/Scar/issues/88)


### Documentation

* align SPEC/ROADMAP/README with shipped reality; lint-warn unsupported anchors ([#96](https://github.com/Daily-Nerd/Scar/issues/96)) ([76e14ce](https://github.com/Daily-Nerd/Scar/commit/76e14cee55518839381cd17753ad8c91dc45acd7)), closes [#90](https://github.com/Daily-Nerd/Scar/issues/90)
* **harvest:** document scorer type-prior as code-repo-calibrated ([#85](https://github.com/Daily-Nerd/Scar/issues/85)) ([cacf586](https://github.com/Daily-Nerd/Scar/commit/cacf5869005a7ec5f0510354629c3287610e6d3c)), closes [#54](https://github.com/Daily-Nerd/Scar/issues/54)

## [0.9.0](https://github.com/Daily-Nerd/Scar/compare/v0.8.0...v0.9.0) (2026-07-01)


### Features

* **cli:** Rich-colored --help via rich-argparse ([#81](https://github.com/Daily-Nerd/Scar/issues/81)) ([7983a85](https://github.com/Daily-Nerd/Scar/commit/7983a85a2069a548ffa676b8c07f5fe928f8971c)), closes [#80](https://github.com/Daily-Nerd/Scar/issues/80)

## [0.8.0](https://github.com/Daily-Nerd/Scar/compare/v0.7.0...v0.8.0) (2026-06-30)


### Features

* **cli:** add --version flag to report installed version ([#76](https://github.com/Daily-Nerd/Scar/issues/76)) ([e45805d](https://github.com/Daily-Nerd/Scar/commit/e45805d01d171e2264a37a102f73a5254d5cedeb)), closes [#75](https://github.com/Daily-Nerd/Scar/issues/75)
* **cli:** Rich output for read commands (TTY-detect + --json) ([#79](https://github.com/Daily-Nerd/Scar/issues/79)) ([3ff9d40](https://github.com/Daily-Nerd/Scar/commit/3ff9d4036138e7c898cae8dc18c9affc26553525))

## [0.7.0](https://github.com/Daily-Nerd/Scar/compare/v0.6.1...v0.7.0) (2026-06-30)


### Features

* durable evidence forms (issue:/url:) to survive squash-merge ([#50](https://github.com/Daily-Nerd/Scar/issues/50)) ([#74](https://github.com/Daily-Nerd/Scar/issues/74)) ([d558849](https://github.com/Daily-Nerd/Scar/commit/d558849652c068a9679617c5ed522b3eefffcc78))


### Bug Fixes

* **harvest:** exclude vendored/scaffold paths from comment-archaeology ([#72](https://github.com/Daily-Nerd/Scar/issues/72)) ([#73](https://github.com/Daily-Nerd/Scar/issues/73)) ([919add4](https://github.com/Daily-Nerd/Scar/commit/919add4b3503b65f866274d97995088a0aa8612a))
* **parser:** strip unquoted inline comments in _field ([#70](https://github.com/Daily-Nerd/Scar/issues/70)) ([03ec578](https://github.com/Daily-Nerd/Scar/commit/03ec578290f8dd8ce4ed436367a12eabbdb5c120))

## [0.6.1](https://github.com/Daily-Nerd/Scar/compare/v0.6.0...v0.6.1) (2026-06-26)


### Bug Fixes

* **plugin:** sync plugin.json + uv.lock to 0.6.0 + drift guard ([#63](https://github.com/Daily-Nerd/Scar/issues/63)) ([fe21ed6](https://github.com/Daily-Nerd/Scar/commit/fe21ed6046ea4cabc8abd2ca681e85d02991be6a))

## [0.6.0](https://github.com/Daily-Nerd/Scar/compare/v0.5.0...v0.6.0) (2026-06-26)


### Features

* **agent:** Packaged scar-authoring skill + Claude Code plugin ([#32](https://github.com/Daily-Nerd/Scar/issues/32)) ([#58](https://github.com/Daily-Nerd/Scar/issues/58)) ([b1eaca7](https://github.com/Daily-Nerd/Scar/commit/b1eaca7f702d86a4e5429c8c085c1537f5505d0d))


### Bug Fixes

* **harvest:** exclude .scars/ tree from candidates (self-ref noise) ([#56](https://github.com/Daily-Nerd/Scar/issues/56)) ([29c2d61](https://github.com/Daily-Nerd/Scar/commit/29c2d6116e23a748df8455170c311023c6578c5c)), closes [#55](https://github.com/Daily-Nerd/Scar/issues/55)

## [0.5.0](https://github.com/Daily-Nerd/Scar/compare/v0.4.0...v0.5.0) (2026-06-13)


### Features

* **harvest:** precision@N reporting CLI — close the measurement loop ([#53](https://github.com/Daily-Nerd/Scar/issues/53)) ([100bd1d](https://github.com/Daily-Nerd/Scar/commit/100bd1d46bbac981a3629b74c237fc0584f5ce05))
* **harvest:** ranking layer — heuristic scorer + label-capture instrument ([#39](https://github.com/Daily-Nerd/Scar/issues/39)) ([7369f73](https://github.com/Daily-Nerd/Scar/commit/7369f738d3fe356a0290cbf05f0654a48587ee9f))
* **lifecycle:** lint warns on evidence commit SHAs unreachable from HEAD ([#44](https://github.com/Daily-Nerd/Scar/issues/44)) ([714357e](https://github.com/Daily-Nerd/Scar/commit/714357e9b6366ec67d71d086cf62d8dafbcae976))
* **lifecycle:** orphan detection — resolution failure, loud in CI ([#34](https://github.com/Daily-Nerd/Scar/issues/34)) ([421a12a](https://github.com/Daily-Nerd/Scar/commit/421a12aae25cc46f6aa40593a6274bb755d4b81b))
* **lifecycle:** partial-anchor rot — surface dead anchors on firing scars ([#40](https://github.com/Daily-Nerd/Scar/issues/40)) ([85fd57e](https://github.com/Daily-Nerd/Scar/commit/85fd57e397055576bd754c3d606417274d6a9d5c))


### Bug Fixes

* **scars:** drop [#6](https://github.com/Daily-Nerd/Scar/issues/6) orphaned receipt, broaden scar [#5](https://github.com/Daily-Nerd/Scar/issues/5) for squash-merge ([#51](https://github.com/Daily-Nerd/Scar/issues/51)) ([4c63ac5](https://github.com/Daily-Nerd/Scar/commit/4c63ac50c648d8ec47190c6045987a276c9fb9bf))
* **scars:** re-anchor 3 ghost pattern anchors to real code ([#42](https://github.com/Daily-Nerd/Scar/issues/42)) ([00a2fcb](https://github.com/Daily-Nerd/Scar/commit/00a2fcb5c41c165f260019ec95bc636b18d17491))
* **scars:** replace 3 orphaned bare commit-SHA receipts with self-contained notes ([#46](https://github.com/Daily-Nerd/Scar/issues/46)) ([a224619](https://github.com/Daily-Nerd/Scar/commit/a224619f47387cce401039bf9ddbb93cb3841641))

## [0.4.0](https://github.com/Daily-Nerd/Scar/compare/v0.3.0...v0.4.0) (2026-06-12)


### Features

* **format:** reserve optional receipt_id field ([#29](https://github.com/Daily-Nerd/Scar/issues/29)) ([47ce933](https://github.com/Daily-Nerd/Scar/commit/47ce933cde02fa1155d0474e98101804cb7b1a80))


### Bug Fixes

* **hooks:** expose lifecycle commands ([#31](https://github.com/Daily-Nerd/Scar/issues/31)) ([dba2c0d](https://github.com/Daily-Nerd/Scar/commit/dba2c0d1c1bd8a0f73880bfab0ff17187eec2fb9)), closes [#30](https://github.com/Daily-Nerd/Scar/issues/30)


### Documentation

* **roadmap:** truth pass — gates resolved, Phase 1 shipped, Phase 2 in progress ([#26](https://github.com/Daily-Nerd/Scar/issues/26)) ([7701a97](https://github.com/Daily-Nerd/Scar/commit/7701a97610f470e7726e7f5fc86932a5101eb255))

## [0.3.0](https://github.com/Daily-Nerd/Scar/compare/v0.2.0...v0.3.0) (2026-06-12)


### Features

* **agents:** multi-agent scar integration — AGENTS.md, MCP server, agent helpers ([#21](https://github.com/Daily-Nerd/Scar/issues/21)) ([52c817f](https://github.com/Daily-Nerd/Scar/commit/52c817fc963f8f829b70de60b772c1097c6f0334))

## [0.2.0](https://github.com/Daily-Nerd/Scar/compare/v0.1.1...v0.2.0) (2026-06-12)


### Features

* **cli:** lifecycle v0 — challenge, archive, review_after surfacing ([#16](https://github.com/Daily-Nerd/Scar/issues/16)) ([0c6fb05](https://github.com/Daily-Nerd/Scar/commit/0c6fb05fbdbb57f8ac9b2a5b558e4cf121c3d5c0)), closes [#14](https://github.com/Daily-Nerd/Scar/issues/14)


### Documentation

* **readme:** scar challenge is planned, not shipped — point to lifecycle issue ([8c6b021](https://github.com/Daily-Nerd/Scar/commit/8c6b021c95299cf40bf6c2d978a0421bb9705cb6))

## [0.1.1](https://github.com/Daily-Nerd/Scar/compare/v0.1.0...v0.1.1) (2026-06-12)


### Bug Fixes

* **hooks:** drafter triggers on revert language only ([#12](https://github.com/Daily-Nerd/Scar/issues/12)) ([547c4bb](https://github.com/Daily-Nerd/Scar/commit/547c4bb21e3521682b6a4046602d6703d88c2cf1)), closes [#11](https://github.com/Daily-Nerd/Scar/issues/11)

/**
 * @file Run Lody wait predicates against scripted `ctx.exec` doubles.
 *
 * Usage: `node tests/lody_wait_harness.js < cases.json`
 *
 * Input, on standard input: `{"cases": [{"program": "...", "scenario": {...}}]}`.
 * Output, on standard output, one entry per case as JSON:
 * `{"result": <predicate return value>, "calls": [...]}` or
 * `{"threw": "<message>", "calls": [...]}`.
 *
 * Each scenario answers the command a template issues:
 *
 * - `isdone`, `list`: `{exitCode, stdout, stderr}`
 * - `head`: `{exitCode, stdout, stderr}`, for `gh pr view --json headRefOid`
 * - `rollup`: `{exitCode, stderr, body}`, where `body` is the `gh pr view` JSON
 *   (`headRefOid` and `statusCheckRollup`) that the template's `--jq` reduces
 * - `status`: `{exitCode, stderr, body}`, where `body` is the REST status object
 * - `comments`: `{exitCode, stderr, pages}`, where `pages` are arrays of comments
 *
 * `rollup`, `status` and `comments` run the template's own `--jq` filter through the real
 * `jq`, once per page for `comments` as `gh api --paginate --jq` does, so the
 * filter is part of what is under test. Any command outside these shapes, a
 * call that is not a single object, or a missing scenario entry throws.
 */
'use strict';
const { execFileSync } = require('node:child_process');

function jq(filter, input) {
  const output = execFileSync('jq', ['-c', filter], { input: JSON.stringify(input) });
  if (output.length > 128 * 1024) throw new Error('command output exceeded 128 KiB');
  return output.toString();
}

function answer(scenario, key) {
  if (!(key in scenario)) throw new Error(`scenario has no ${key} response`);
  const r = scenario[key];
  return { exitCode: r.exitCode, signal: null, stdout: r.stdout ?? '', stderr: r.stderr ?? '' };
}

function makeCtx(scenario, calls) {
  return {
    async exec(...rest) {
      if (rest.length !== 1 || typeof rest[0] !== 'object' || rest[0] === null) {
        throw new Error('ctx.exec takes exactly one object');
      }
      const { command, args } = rest[0];
      if (typeof command !== 'string' || !Array.isArray(args)) {
        throw new Error('ctx.exec needs command and args');
      }
      calls.push([command, ...args]);
      if (command === 'comenq' && args[0] === 'isdone') return answer(scenario, 'isdone');
      if (command === 'comenq' && args[0] === 'list') return answer(scenario, 'list');
      if (command === 'gh' && args[0] === 'pr' && args[1] === 'view') {
        if (args.includes('statusCheckRollup') || args.some((a) => /statusCheckRollup/.test(a))) {
          if (!args.includes('--jq')) throw new Error('rollup read without --jq');
          const r = scenario.rollup;
          if (r.exitCode !== 0) return answer(scenario, 'rollup');
          return {
            exitCode: 0, signal: null, stderr: '',
            stdout: jq(args[args.indexOf('--jq') + 1], r.body),
          };
        }
        return answer(scenario, 'head');
      }
      if (command === 'gh' && args[0] === 'api') {
        const filter = args[args.indexOf('--jq') + 1];
        if (args.includes('--jq') === false) throw new Error('gh api without --jq');
        if (/\/status$/.test(args.find((a) => a.startsWith('repos/')) ?? '')) {
          const r = scenario.status;
          if (r.exitCode !== 0) return answer(scenario, 'status');
          return { exitCode: 0, signal: null, stdout: jq(filter, r.body), stderr: '' };
        }
        if (/\/comments$/.test(args.find((a) => a.startsWith('repos/')) ?? '')) {
          if (!args.includes('--paginate')) throw new Error('comments read must paginate');
          const r = scenario.comments;
          if (r.exitCode !== 0) return answer(scenario, 'comments');
          return {
            exitCode: 0, signal: null, stderr: '',
            stdout: r.pages.map((page) => jq(filter, page)).join(''),
          };
        }
      }
      throw new Error(`unexpected command: ${command} ${args.join(' ')}`);
    },
    async read() { throw new Error('unexpected ctx.read'); },
    async fetch() { throw new Error('unexpected ctx.fetch'); },
  };
}

(async () => {
  const input = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
  const out = [];
  for (const { program, scenario } of input.cases) {
    const calls = [];
    try {
      const fn = (0, eval)(`(${program})`);
      const result = await fn({ ctx: makeCtx(scenario, calls) });
      out.push({ result, calls });
    } catch (error) {
      out.push({ threw: String(error.message ?? error), calls });
    }
  }
  process.stdout.write(JSON.stringify(out));
})();

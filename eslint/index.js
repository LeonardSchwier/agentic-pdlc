const SOURCE = ["**/*.{js,jsx,mjs,cjs,ts,tsx,mts,cts,svelte}"];
const TIMERS = ["setTimeout", "setInterval", "requestAnimationFrame", "requestIdleCallback"];
const HOSTS = ["window", "globalThis", "self"];

const TIMER_MESSAGE =
  "Timers paper over ordering and lifecycle bugs and leak work after teardown. Wait for the event, promise or state change itself. Real scheduling belongs in the one module listed in timerModules.";
const EFFECT_MESSAGE =
  "Effects need nuance agents get wrong: derive the value during render, handle it in the event handler, or use the project's designated hook listed in effectModules.";

export const rules = {
  "no-restricted-globals": ["error", ...TIMERS.map((name) => ({ name, message: TIMER_MESSAGE }))],
  "no-restricted-properties": [
    "error",
    ...HOSTS.flatMap((object) => TIMERS.map((property) => ({ object, property, message: TIMER_MESSAGE }))),
  ],
  "no-restricted-imports": [
    "error",
    {
      paths: ["react", "preact/hooks", "preact/compat"].map((name) => ({
        name,
        importNames: ["useEffect", "useLayoutEffect", "useInsertionEffect"],
        message: EFFECT_MESSAGE,
      })),
    },
  ],
  "no-restricted-syntax": [
    "error",
    { selector: "MemberExpression[object.name='React'][property.name=/^use(Layout|Insertion)?Effect$/]", message: EFFECT_MESSAGE },
    { selector: "CallExpression[callee.name='$effect']", message: EFFECT_MESSAGE },
    { selector: "CallExpression[callee.object.name='$effect']", message: EFFECT_MESSAGE },
  ],
};

export const typescriptRules = {
  "@typescript-eslint/no-explicit-any": [
    "error",
    { fixToUnknown: false, ignoreRestArgs: false },
  ],
};

export default function factory({ files = SOURCE, typescript = true, timerModules = [], effectModules = [] } = {}) {
  const configs = [{ name: "agentic-pdlc/bans", files, rules: { ...rules, ...(typescript ? typescriptRules : {}) } }];
  if (timerModules.length) {
    configs.push({
      name: "agentic-pdlc/timer-modules",
      files: timerModules,
      rules: { "no-restricted-globals": "off", "no-restricted-properties": "off" },
    });
  }
  if (effectModules.length) {
    configs.push({
      name: "agentic-pdlc/effect-modules",
      files: effectModules,
      rules: { "no-restricted-imports": "off", "no-restricted-syntax": "off" },
    });
  }
  return configs;
}

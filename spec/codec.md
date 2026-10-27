# Tool codecs: how actions travel over the tool interface

```
Call      = (qualified "env.action", args: JSON object)       # the internal, deep representation
Codec     = tools(env) -> [ToolSpec]; segments(env) -> [Segment]; decode(tool_use) -> [Call] | error
native    = one provider tool per action, `env__action`, input schema = the action's schema
meta      = one provider tool `call(code: str)`; code = Python call syntax, parsed, never evaluated
```

- **[T-1]** Inside a mind, an action call is always a qualified name `env.action` plus a JSON object of
  arguments. How calls are encoded on the provider's tool-use interface is a pluggable codec, chosen per mind.
  Every codec decodes one provider tool use into a list of such calls; type checking, execution, results and
  records after decoding are the same for all codecs. The reference implementation has `native` (the default:
  one tool per action, named `env__action`) and `meta` (one tool `call` whose input is code).
- **[T-2]** Every decoded call is type-checked against its action's JSON schema before it runs, in every codec
  (`schema_check`: `type`, `properties`, `required`, `additionalProperties: false`, `enum`, `minimum`/`maximum`,
  `minLength`/`maxLength`, `items`, `minItems`/`maxItems`; `bool` is not a number). A call that fails the check
  is not executed, and the error names the argument's path and what was expected. Schema keywords that strict
  tool use does not accept are left out of native tool schemas (noted in the description instead) and enforced
  by this check.
- **[T-3]** In `meta`, the tool array is one tool, `call`, whose definition does not depend on the environments:
  plugging environments in or out changes a context segment, never the tools.
- **[T-4]** The `meta` codec renders the signatures of all actions into one stable segment, as Python-like stubs
  sorted by qualified name: `xirang.say(text: str, tone: Literal["neutral", "cheerful"] = ...) -> str`, required
  parameters first, optional ones marked `= ...`, the description and parameter notes indented below. The
  segment is a pure function of the actions' names, descriptions and schemas (byte-identical otherwise). It is
  placed at the end of the stable tier and takes over the stable tier's cache breakpoint.
- **[T-5]** `meta` code is parsed with a Python parser and never evaluated. It must consist of expression
  statements of the form `env.action(...)` whose arguments are literals: strings, numbers (with an optional
  sign), booleans, `None`, lists, and dicts with string keys; the JSON names `true`, `false` and `null` are
  accepted too. Names, attribute access, nested calls, operators, f-strings, `*args` and `**kwargs` are
  rejected, as are unknown actions and more than 16 calls or 20000 characters per tool use. Positional
  arguments bind in signature order. Error messages point at the offending line and say how to fix it. A tool
  use that is rejected runs none of its calls.
- **[T-6]** The calls of one tool use are type-checked together before any of them runs; if one fails, none
  runs. They then run in order, and the first call that fails stops the rest, which are reported as not
  executed. Every provider tool use gets exactly one tool result; in `meta` it lists one numbered result per
  call.
- **[T-7]** Each executed call emits its own `action` step event and gets its own action record, with its
  qualified name and arguments, whichever codec carried it; so episode history and world mirroring see the
  actual actions. A tool use that cannot be decoded is recorded once, as an error, under the tool's name.

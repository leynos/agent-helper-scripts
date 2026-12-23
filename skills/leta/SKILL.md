---
name: leta
description: Navigate known symbols (definitions, references, calls) through LSP.
---

# Leta - LSP Enabled Tools for Agents

Leta provides semantic code navigation using Language Server Protocol. Unlike
text-based search tools, Leta understands code structure and can find symbol
definitions, references, implementations, and more.

## Scope

Use leta for symbol navigation when the symbol name is known, or when
structural answers are needed about code: where a function is defined, what
references it, what it calls, and which types implement an interface.

Use ripgrep for exact-text searches: string literals, comments, config values,
textual occurrences of a symbol name, and text in files leta doesn't parse
(Markdown, YAML, and so on). Use GrepAI for intent-based search when the symbol
name is unknown (see the `grepai` skill).

## Choosing a command

| Task                                                       | Command                                            |
| ---------------------------------------------------------- | -------------------------------------------------- |
| View a function or class with a known name                 | `leta show <symbol_name>`                          |
| View a function with surrounding context                   | `leta show <symbol_name> -n 5`                     |
| Browse what a file defines                                 | `leta grep ".*" "path/to/file" -k function,method` |
| Find where a function is defined                           | `leta grep "<function_name>" -k function,method`   |
| Find usages or references of a symbol                      | `leta refs <symbol_name>`                          |
| Find where a symbol is imported or wired up                | `leta refs <symbol_name>`                          |
| Find symbols whose names match a concept name pattern      | `leta grep "<concept>" -k function,method`         |
| Find code for a concept with unknown symbol names          | `grepai search` (see the `grepai` skill)           |
| Explore project structure                                  | `leta files`                                       |
| Find interface implementations                             | `leta implementations <interface>`                 |
| Trace code flow through calls                              | `leta calls --to/--from <function>`                |
| Get an overview before reading a function's implementation | `leta calls --from <function>`                     |
| See how functions connect across files                     | `leta calls --from <function>`                     |

Use leta for symbol navigation when the symbol name is known. Use ripgrep for
exact-text searches, including string literals, comments, config values, and
textual occurrences of a symbol name.

## Reading files

Read a whole file only when its content is needed as a whole. To understand a
specific symbol, use:

- `leta show <symbol>` if the symbol name is known
- `leta grep ".*" path/to/file -k function,method` to see what functions exist
  in a file
- `leta refs <symbol>` to find where something is used

To see where a function is imported or wired into routes, use
`leta refs <function_name>`. It shows imports, URL configuration, and every
usage site.

## When to Use leta vs ripgrep-like tools

Use leta for:

- Finding where a function/class/method is defined
- Finding all usages of a symbol
- Understanding call hierarchies (what calls what)
- Finding interface implementations
- Semantic refactoring (rename symbol across codebase)
- Exploring project structure with symbol information
- Viewing a symbol's implementation when its name is known

Use ripgrep-like tools for:

- Searching for literal strings in comments, docs, or config files (not code)
- Multi-word phrase search in non-code content
- Searching for library/external symbols not defined in the workspace
- Pattern matching in string literals or configuration
- Searching in file types leta doesn't understand (markdown, yaml, etc.)

Use `leta grep` for finding where a function/class is defined, `leta refs` for
finding where a symbol is used, and `leta grep "<concept>" -k function,method`
for symbols whose names match a concept. When the concept's symbol names are
unknown, use GrepAI instead, because `leta grep` searches symbol names only.

## Quick Start

Before using leta on a new project, add it as a workspace:

```bash
leta workspace add /path/to/project
```

## Core Commands

### `leta show` - View Symbol Definition

Print the full body of a function, class, or method. Use this instead of
reading a file when the symbol name is known.

```bash
# Show a function
leta show handle_request

# Show a method on a class
leta show UserRepository.add_user

# Show with surrounding context
leta show parse_config -n 5

# Limit output length
leta show COUNTRY_CODES --head 50
```

**Symbol formats:**

- `SymbolName` - Find by name
- `Parent.Symbol` - Qualified name (Class.method)
- `path:Symbol` - Filter by file path
- `path:Parent.Symbol` - Path + qualified name

### `leta grep` - Find Symbol Definitions

Search for symbols matching a regex pattern. Only searches symbol names, not
file contents. Use this when looking for where something is defined.

```bash
leta grep PATTERN [PATH_REGEX] [OPTIONS]
```

The optional PATH_REGEX argument filters files by matching a regex against the
relative file path.

```bash
# Find all functions/methods starting with "test"
leta grep "^test" -k function,method

# Find a class and show its documentation
leta grep "UserRepository" -k class -d

# Find all methods in a specific file
leta grep ".*" "server\.py" -k method

# Find symbols in Python files only
leta grep "validate" '\.py$' -k function

# Find symbols in a specific directory
leta grep "User" "models/"

# Find symbols in test files
leta grep "test" "test/"

# Find public Go functions (capitalized)
leta grep "^[A-Z]" '\.go$' -k function -C
```

**Options:**

- `-k, --kind TEXT` - Filter by kind: class, function, method, variable,
  constant, interface, struct, enum, property, field, constructor, module,
  namespace, package, typeparameter
- `-d, --docs` - Include documentation/docstrings
- `-x, --exclude TEXT` - Exclude files matching regex (repeatable)
- `-C, --case-sensitive` - Case-sensitive matching. Note that `leta grep` is
  case-insensitive by default
- `--head N` - Maximum results to return (default: 200)

### `leta files` - Project Overview

Show source file tree with line counts. Good starting point for exploring a
project. When a project tree with line counts is needed, `leta files` prints
not just the filenames, but a full tree of files (excluding `.git`,
`__pycache__`, etc.), and their sizes and line counts. When the output may
exceed the token budget, pipe it through `| head -n1000` for example.

```bash
# Overview of entire project
leta files

# Only show src/ directory
leta files src/

# Exclude test directories (regex pattern)
leta files -x test -x vendor

# Only show Python files
leta files -f '\.py$'
```

### `leta refs` - Find All References

Find where a symbol is used. `leta refs` understands code structure and avoids
false positives from comments or similarly named symbols.

```bash
# Find all usages of a function
leta refs validate_email

# Find with context lines
leta refs UserRepository.save -n 2

# Find where a class is instantiated or referenced
leta refs UserRepository
```

### `leta calls` - Call Hierarchy

When an architectural overview is needed before reading a function's
implementation, `calls` shows what a function depends on or what depends on it,
without reading code to reconstruct the call graph.

```bash
# What does main() call? (understand dependencies before reading code)
leta calls --from main

# What calls validate_email()? (find all callers)
leta calls --to validate_email

# Find path from one function to another
leta calls --from main --to save_to_db

# Include stdlib/dependency calls
leta calls --from process_request --include-non-workspace
```

**When to use `calls`:**

- A function was found and its high-level behaviour is needed → `--from`
- Where and how a function is used is needed → `--to`
- Data flow through a system is being traced → combine `--from` and `--to`
- The architecture is needed before diving into implementation details

### `leta implementations` - Find Implementations

Find all implementations of an interface or abstract method.

```bash
# Find all classes implementing Storage interface
leta implementations Storage

# Find implementations of a specific method
leta implementations Validator.validate
```

### `leta supertypes` / `leta subtypes` - Type Hierarchy

Navigate class inheritance.

```bash
# What does this class extend/implement?
leta supertypes MyDatabaseStorage

# What classes extend this one?
leta subtypes BaseHandler
```

### `leta declaration` - Find Declaration

Find where a symbol is declared (useful for variables, parameters).

```bash
leta declaration config_path
```

## Refactoring Commands

### `leta rename` - Rename Symbol

Rename a symbol across the entire workspace. Updates all references.

```bash
# Rename a function
leta rename old_function_name new_function_name

# Rename a method
leta rename UserRepository.add_user create_user
```

### `leta mv` - Move File and Update Imports

Move/rename a file and update all import statements.

```bash
leta mv src/user.ts src/models/user.ts
```

## Common Workflows

### Exploring Unfamiliar Code

```bash
# 1. Get project overview
leta files

# 2. Find main entry points
leta grep "^main$\|^Main$" -k function,method

# 3. Trace what main calls
leta calls --from main --max-depth 2

# 4. Find key classes
leta grep "Repository$\|Service$\|Handler$" -k class -d
```

### Understanding a Function

```bash
# 1. Get the high-level overview: what does it call?
leta calls --from process_request

# 2. Who calls this function?
leta calls --to process_request

# 3. Read the implementation (with context from steps 1-2)
leta show process_request

# 4. Find all usages/references
leta refs process_request
```

### Finding Interface Implementations

```bash
# 1. Find the interface
leta grep "Storage" -k interface -d

# 2. Find all implementations
leta implementations Storage

# 3. Look at a specific implementation
leta show FileStorage
```

## Fallback Policy

If leta is unavailable or still returns unusable results after the checks below:

1. State the failure mode clearly.
2. If the binary is missing or a query fails because the language server is
   unavailable, fall back to ripgrep for symbol names and scoped file reads for
   definitions. This applies whether the failure appears at
   `leta workspace add .` or at a later query, because registration can succeed
   before the language server is started.
3. If the error instead reports a missing workspace, register it with
   `leta workspace add .` and retry once before falling back.
4. Keep follow-up file reads tightly scoped. Treat search results as
   candidates, not proof of a definition or reference.

## Tips

1. **Use `leta files` when project structure is needed** before diving in.

2. **Use `-d` flag** with grep to see documentation - helps understand what
   symbols do.

3. **Combine with ripgrep-like tools** - use leta for "where is X
   defined/used?" and ripgrep-like tools for "where does string Y appear?"

4. **Symbol formats are flexible** - if `SymbolName` is ambiguous, qualify it
   with `path:Symbol` or `Parent.Symbol`.

5. **Check workspace first** - if commands fail, ensure `leta workspace add`
   has been run.

6. **Don't redirect stderr** (e.g., `2>/dev/null`) - when a symbol is
   ambiguous, leta outputs disambiguation options to stderr showing how to
   qualify the symbol name. Those options are needed to fix the command.

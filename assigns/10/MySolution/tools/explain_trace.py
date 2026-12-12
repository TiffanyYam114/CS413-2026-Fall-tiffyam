"""Reproduce the report's source-to-value and two-target compilation example.

From assigns/10: python -B -m MySolution.tools.explain_trace
No accounts, database, secrets or generated code execution are involved.
"""
from MySolution.Assig07.lambda_service import lambda3


def main():
    source = 'let x = 40 in x + 2 end'
    print('SOURCE:', source)
    print('TOKENS:', [(t.kind, t.text) for t in lambda3._tokens(source)])
    expression, typ = lambda3.d0exp_parse_and_typecheck(source)
    print('AST:', expression)
    print('TYPE:', lambda3.format_type(typ))
    print('VALUE:', lambda3.d0val_format(lambda3.d0exp_evaluate(expression)))
    for target, compile in [('python', lambda3.d0exp_compile),
                            ('javascript', lambda3.d0exp_compile_js)]:
        code = compile(expression)
        marker = 'def _lambda_main():' if target == 'python' else 'function _lambda_main() {'
        print('\n' + target.upper() + ' (main only; full output includes runtime helpers):')
        print(code[code.index(marker):])


if __name__ == '__main__':
    main()

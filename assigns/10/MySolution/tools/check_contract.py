import json
import re
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from openapi_spec_validator import validate

folder = Path(__file__).resolve().parents[1]
spec_path = folder / 'openapi.yaml'
spec = yaml.safe_load(spec_path.read_text(encoding='utf-8'))
validate(spec, base_uri=spec_path.as_uri())
print('PASS: YAML parses and OpenAPI 3.1 validates, including local RPC references.')

def resolve(value):
    if '$ref' not in value:
        return value
    ref = value['$ref']
    if not ref.startswith('#/'):
        return value
    current = spec
    for part in ref[2:].split('/'):
        current = current[part]
    return current

def check(value):
    if isinstance(value, dict):
        if '$ref' in value:
            ref = value['$ref']
            if ref.startswith('#/'):
                resolve(value)
            else:
                assert (folder / ref.split('#')[0]).is_file(), ref
        for child in value.values():
            check(child)
    elif isinstance(value, list):
        for child in value:
            check(child)

check(spec)
examples = 0
protected = 0
unsafe = 0
for path, item in spec['paths'].items():
    for method, op in item.items():
        if method not in {'get', 'post', 'put', 'delete'}:
            continue
        if path.startswith('/api/v1/') and (path.startswith(('/api/v1/programs', '/api/v1/collections')) or path in ['/api/v1/auth/logout', '/api/v1/auth/me', '/api/v1/auth/password']):
            assert op['security'] == [{'SessionCookie': []}], (path, method)
            assert '401' in op['responses']
            protected += 1
        if path.startswith('/api/v1/') and method in {'post', 'put', 'delete'}:
            names = {resolve(p)['name'] for p in op.get('parameters', [])}
            assert {'Origin', 'X-CSRF-Token'} <= names, (path, method)
            assert '403' in op['responses']
            unsafe += 1
        for section in [op.get('requestBody', {}), *op['responses'].values()]:
            for media in resolve(section).get('content', {}).values():
                schema = media['schema']
                if schema.get('$ref', '').startswith('./'):
                    schema = json.loads((folder / schema['$ref'][2:]).read_text(encoding='utf-8'))
                else:
                    schema = dict(schema, components=spec['components'])
                validator = Draft202012Validator(schema, format_checker=FormatChecker())
                values = ([media['example']] if 'example' in media else [])
                values += [entry['value'] for entry in media.get('examples', {}).values()]
                for value in values:
                    validator.validate(value)
                    examples += 1
print(f'PASS: {protected} protected operations require sessions; {unsafe} unsafe REST operations require Origin and CSRF.')
print(f'PASS: {examples} OpenAPI request/response examples match their schemas.')

for schema in spec['components']['schemas'].values():
    Draft202012Validator.check_schema(schema)
for name in ['Credentials', 'LoginInput', 'PasswordInput', 'ProgramInput', 'CollectionInput', 'CaseInput']:
    schema = dict(spec['components']['schemas'][name], components=spec['components'])
    assert schema['additionalProperties'] is False
    assert not {'owner_id', 'user_id'} & schema['properties'].keys()

for doc in ['API.md', 'Assig07/RPC.md']:
    text = (folder / doc).read_text(encoding='utf-8')
    for block in re.findall(r'```json\s*\n(.*?)\n```', text, re.S):
        json.loads(block)
    for target in re.findall(r'\]\(([^)]+)\)', text):
        if not target.startswith(('https:', 'http:', '#')):
            assert (folder / doc).parent.joinpath(target.split('#')[0]).is_file(), target
print('PASS: schema definitions, input ownership-field exclusions, Markdown JSON blocks, and document links.')

# Adapter fixtures

| Case | Expected analysis boundary |
|---|---|
| Unquoted HR.Customer | Fold unquoted components to uppercase for Oracle and lowercase for PostgreSQL. Include schema in the canonical ID. |
| Quoted mixed-case identifiers | Preserve case per component, including columns. Verify the adapter's ID builder supports quoting before claiming coverage. |
| An Oracle package declaration using HR.EMP.SALARY%TYPE | Record the explicit column anchor with its declaration line. Leave indirect anchors unresolved. |
| EXECUTE IMMEDIATE with concatenated input | Record the dynamic boundary and unknown target with source evidence. |
| Synonym or database link | Emit the observed name and metadata dependency. Resolve only against supplied mappings. |
| PostgreSQL unqualified relation with unspecified search path | Preserve a symbolic reference for the separate linker. Record missing namespace context. |

An inventory suffix identifies a routing candidate. A SQL parser accepting a statement establishes syntax coverage only for that fixture. Verify extracted symbols and references independently against the original text.

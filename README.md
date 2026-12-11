# Business Monitoring backend

Install this module alongside Social Protection and Project Social Protection. The API is available only in TRAINING deployments.

In **Django admin > Module configurations**, add a backend entry for `business_monitoring`. Copy the programme definitions from `business-monitoring-config.example.json` and check the Benefit Plan codes for your deployment. The example contains RMEP and UPG. Each saved record keeps the question definitions and answers from its form version.

Assign the following **Business Monitoring** rights in Role Management after deploying the backend and frontend modules. Confirm the role names in each hub with the deployment owner.

| Right | ID |
| --- | --- |
| View monitoring records | 172001 |
| Submit monitoring records | 172002 |
| Edit monitoring records | 172003 |
| Delete monitoring records | 172004 |

Give monitoring reviewers **View**. Give field staff **View** and **Submit**. Add **Edit** to roles responsible for corrections and **Delete** to roles authorised to remove records. Assign these rights alongside the user's existing Benefit Plan access. On sites with legacy grants, reassign the new IDs to the corresponding authorised roles. The legacy import does not carry over old permission IDs.

Benefit Plan access still applies. Staff with Edit can edit their own records. MIS administrators can edit other records within their access. Staff with Delete can remove any monitoring record within their Benefit Plan access. Edits and deletions retain the previous answers and the user who made the change in Django history.

## Training hub entry

Jobs Now and UMEP hub integration and role verification are tracked in [issue #56](https://github.com/nlgfc2024/openimis-be-project_social_protection_py/issues/56). Add the module to each backend hub's `openimis.json` after this PR is merged and use the release ref for that hub.

```json
{
  "name": "business_monitoring",
  "pip": "git+https://github.com/nlgfc2024/openimis-be-business_monitoring_py.git@mw/develop#egg=openimis-be-business_monitoring"
}
```

## Existing installations

Apply `python manage.py migrate business_monitoring`. Confirm with the deployment owner whether the original Social Protection implementation was enabled on UAT or any other target. Use the import only where legacy monitoring forms or records must be transferred. Check the paid and unpaid worker labels in the imported configuration and include "(exclude owners)" where appropriate. Pause monitoring writes during that cutover. Run `python manage.py import_legacy_business_monitoring --dry-run` first, then run it again without `--dry-run`. The command copies configuration and preserves record IDs, programme enrolment links, dates, and deleted status. Existing destination records and programme definitions take precedence. The legacy source stays available for comparison, and rerunning the command does not duplicate records. Earlier answer versions and editors were not recorded by the original implementation.

Load the matching frontend module after the backend is available. The original Social Protection implementation must be absent from the running schema so only the standalone module owns these GraphQL fields.

# Automate creation of TFE organization and CLI workspace

This repo is a python script used to create TFE organization and CLI workspace using the TFE API End points

## Steps
- Clone the repository
```
git clone git@github.com:mohamed-hashicorp/tfe-api-org-workspace.git
```

- Change directory
```
cd tfe-api-org-workspace
```

- Export the following environment variables
```
export TFE_TOKEN="xxxx"
export TFE_HOSTNAME="terraform.example.com"
```
- Export TFE certificate
```
openssl s_client -showcerts -connect aws-tfe-docker-dm.mohamed-abdelbaset.sbx.hashidemos.io:443 </dev/null 2>/dev/null \
  | openssl x509 -outform PEM > tfe-ca.pem
export TFE_CA_BUNDLE="$PWD/tfe-ca.pem"
```

- Run the code
```
python3 api_org_workspace.py
Target: https://aws-tfe-docker-dm.mohamed-abdelbaset.sbx.hashidemos.io/api/v2

[org]       'my-api-org' already exists -- reusing
[workspace] 'my-api-workspace' already exists -- reusing (ws-td5KzvFL8UT95CN9)
[config]    created configuration version (cv-BcfZdJbnXRrDaurN)
[config]    uploaded 233 bytes of config
[config]    cv status: uploaded
[run]       created run (run-mboAeqhvgtytdYBX)
[run]       status: pending
[run]       status: planning
[run]       status: planned

Done. View the run at:
  https://aws-tfe-docker-dm.mohamed-abdelbaset.sbx.hashidemos.io/app/my-api-org/workspaces/my-api-workspace/runs/run-mboAeqhvgtytdYBX
```

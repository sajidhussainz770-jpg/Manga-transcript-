# Deploy from your phone (no PC, no SSH)

You need: a phone browser, a free GitHub account, a free Oracle Cloud account.

## 1. Put the files on GitHub
1. In the GitHub site (or app), create a new **public** repository named `manga-script-web`.
2. Tap Add file > Upload files, and select ALL project files at once:
   app.py, ocr_engine.py, index.html, requirements.txt, Dockerfile,
   docker-compose.yml, Caddyfile.
   (Everything is in one flat folder on purpose, so no subfolders to create.)
3. Commit.

## 2. Create the VM with the auto-install script
1. In your phone browser, open cloud.oracle.com (use "Desktop site" if the page is cramped) and sign up.
2. Compute > Instances > Create instance.
3. Image: Ubuntu (aarch64). Shape: VM.Standard.A1.Flex with 2 OCPU and 12 GB.
4. Keep "Assign a public IPv4 address" on. For the SSH key, choose "Generate a key pair" (you won't need it).
5. Open Show advanced options > Management > "Paste cloud-init script" and paste the contents of `cloud-init.sh`
   with your GitHub username put in the REPO line.
6. Create.

## 3. Open the web ports in Oracle's network
Networking > Virtual cloud networks > your VCN > Security > default security list > Add ingress rules:
two rules, Source CIDR 0.0.0.0/0, protocol TCP, destination port 80, and another for 443.

## 4. Wait, then open the site
The install builds PyTorch and downloads models, about 20 to 30 minutes after the VM shows "Running".
Your address is https://<your-ip-with-dashes>.sslip.io
(e.g. IP 129.146.10.20 becomes https://129-146-10-20.sslip.io).
The first load can take a minute while the HTTPS certificate is issued.

## If it doesn't load
Open Cloud Shell in the Oracle console (the >_ icon, works on phones) or an SSH app such as Termius, then:
    ssh ubuntu@<public-ip>
    sudo tail -50 /var/log/cloud-init-output.log
    cd /opt/app && sudo docker compose logs --tail 50

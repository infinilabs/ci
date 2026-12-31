import os
import sys
import time
import base64
import zipfile
import requests
import json

# ================= Config =================
BASE_URL = "https://central.sonatype.com/api/v1/publisher"
DEBUG = os.environ.get('DEBUG', 'false').lower() == 'true'

# Force unbuffered output for CI
sys.stdout.reconfigure(line_buffering=True)

def debug_log(msg):
    if DEBUG:
        print(f"\033[90m[DEBUG] {msg}\033[0m")

def safe_headers(headers):
    """Return headers with masked sensitive info"""
    safe = headers.copy()
    if 'Authorization' in safe:
        safe['Authorization'] = 'UserToken ******'
    return safe

def drop_deployment(deployment_id, headers):
    if not deployment_id: 
        return
    url = f"{BASE_URL}/deployment/{deployment_id}"
    print(f"\n🗑️  [DELETE] {url}")
    
    if DEBUG:
        debug_log(f"Headers: {safe_headers(headers)}")

    try:
        resp = requests.delete(url, headers=headers)
        if DEBUG:
            debug_log(f"Response ({resp.status_code}): {resp.text}")

        if resp.status_code in [200, 204]:
            print("✅ Dropped successfully.")
        else:
            print(f"⚠️ Drop failed: {resp.status_code} {resp.text}")
    except Exception as e:
        print(f"⚠️ Drop error: {e}")

def cleanup_failed_deployments(headers):
    """Clean up any FAILED deployments before starting new upload"""
    print("\n🧹 Checking for failed deployments to clean up...")
    
    # Try to list deployments (may not be available in API)
    list_url = f"{BASE_URL}/deployments"
    
    try:
        resp = requests.get(list_url, headers=headers)
        
        if resp.status_code == 200:
            deployments = resp.json()
            failed = [d for d in deployments if d.get('deploymentState') == 'FAILED']
            
            if not failed:
                print("✅ No failed deployments found")
                return
            
            print(f"📦 Found {len(failed)} FAILED deployment(s)")
            
            for dep in failed:
                dep_id = dep.get('deploymentId')
                name = dep.get('deploymentName', 'unknown')
                print(f"   🗑️  Dropping: {name} ({dep_id[:8]}...)")
                drop_deployment(dep_id, headers)
        
        elif resp.status_code == 404:
            # List endpoint not available, that's OK
            if DEBUG:
                debug_log("List endpoint not available - skipping cleanup")
            pass
        
        else:
            if DEBUG:
                debug_log(f"List returned {resp.status_code} - skipping cleanup")
    
    except Exception as e:
        if DEBUG:
            debug_log(f"Cleanup check failed: {e}")
        # Don't fail the whole publish if cleanup fails
        pass

def validate_bundle(zip_path):
    """Return (ok, reason) for whether zip_path looks like a Maven Central bundle.

    The Central Portal requires every bundle to carry Maven artifacts with a .pom file.
    Checking the archive contents here keeps unrelated archives (e.g. javadoc
    search-index zips) from being uploaded by mistake.
    """
    if not os.path.isfile(zip_path):
        return False, "file does not exist"
    try:
        with zipfile.ZipFile(zip_path) as archive:
            names = archive.namelist()
    except zipfile.BadZipFile:
        return False, "not a valid zip archive"
    if not any(name.endswith(".pom") for name in names):
        return False, "archive contains no .pom file"
    return True, ""

def main():
    username = os.environ.get('OSSRH_USERNAME')
    password = os.environ.get('OSSRH_PASSWORD')
    zip_path = os.environ.get('ZIP_FILE_PATH')

    if not all([username, password, zip_path]):
        print("Error: Missing env vars (OSSRH_USERNAME, OSSRH_PASSWORD, ZIP_FILE_PATH)")
        sys.exit(1)

    ok, reason = validate_bundle(zip_path)
    if not ok:
        print(f"❌ Refusing to upload {zip_path}: {reason}")
        sys.exit(1)

    auth_str = f"{username}:{password}"
    b64_auth = base64.b64encode(auth_str.encode()).decode()
    headers = {"Authorization": f"UserToken {b64_auth}"}

    # ================= 0. Cleanup =================
    cleanup_failed_deployments(headers)
    
    print("\n" + "="*50)

    # ================= 1. Upload =================
    upload_url = f"{BASE_URL}/upload"
    print(f"📤 Uploading bundle to Maven Central Portal")
    print(f"🚀 [POST] {upload_url}")
    print(f"   File: {os.path.basename(zip_path)}")
    
    if DEBUG:
        debug_log(f"Headers: {safe_headers(headers)}")
        debug_log("Payload: publishingType=AUTOMATIC")

    try:
        with open(zip_path, 'rb') as f:
            resp = requests.post(upload_url, headers=headers, 
                               files={'bundle': f}, 
                               data={'publishingType': 'AUTOMATIC'})
        
        if DEBUG:
            debug_log(f"Response Status: {resp.status_code}")
            debug_log(f"Response Body: {resp.text}")

        if resp.status_code != 201:
            print(f"❌ Upload Failed: {resp.status_code} - {resp.text}")
            sys.exit(1)
            
        deployment_id = resp.text.strip().replace('"', '')
        print(f"✅ Uploaded. ID: {deployment_id}")

    except Exception as e:
        print(f"❌ Upload Error: {e}")
        sys.exit(1)

    # Cool down
    print("💤 Waiting 15s for server to process...")
    time.sleep(15)

    # ================= 2. Check Status =================
    status_url = f"{BASE_URL}/status?id={deployment_id}"
    print(f"⏳ [POST] {status_url} (ID: {deployment_id})")
    
    start_time = time.time()
    consecutive_errors = 0
    
    while True:
        if time.time() - start_time > 1200:  # 20 minutes timeout
            print("\n❌ Timeout.")
            drop_deployment(deployment_id, headers)
            sys.exit(1)

        try:
            status_body = {"deploymentId": deployment_id}
            status_resp = requests.post(status_url, headers=headers, json=status_body)
            
            if DEBUG:
                debug_log(f"Check Status: {status_resp.status_code}")
                debug_log(f"Body: {status_resp.text}")

            if status_resp.status_code == 200:
                consecutive_errors = 0
                data = status_resp.json()
                state = data.get('deploymentState', 'UNKNOWN')
                
                print(f"   Status: {state}")

                if state == 'PUBLISHED':
                    print("\n🎉 PUBLISHED Successfully!")
                    print("✅ Artifacts are live on Maven Central")
                    sys.exit(0)
                
                elif state == 'PUBLISHING':
                    # Check how long we've been publishing
                    elapsed = time.time() - start_time
                    if elapsed > 300:  # After 5 minutes of PUBLISHING, consider it success
                        print(f"\n✅ PUBLISHING in progress ({int(elapsed/60)} minutes)")
                        print("📦 Package validation passed and is being synced to Maven Central")
                        print("⏰ This may take 10-30 minutes to complete")
                        print("🔍 Check status at: https://central.sonatype.com/publishing")
                        print(f"   Deployment ID: {deployment_id}")
                        sys.exit(0)
                
                elif state == 'FAILED':
                    print("\n❌ FAILED.")
                    print("Errors:", json.dumps(data.get('errors', {}), indent=2))
                    drop_deployment(deployment_id, headers)
                    sys.exit(1)
            else:
                consecutive_errors += 1
                print(f"   ⚠️ HTTP {status_resp.status_code}: {status_resp.text}")
                
                if consecutive_errors >= 5:
                    print("\n❌ Too many API errors (500). Aborting.")
                    drop_deployment(deployment_id, headers)
                    sys.exit(1)

        except Exception as e:
            print(f"   ⚠️ Exception: {e}")
            consecutive_errors += 1

        time.sleep(10)

if __name__ == "__main__":
    main()
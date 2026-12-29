"""Check prices.json against the public AWS price lists (no AWS account needed).

Savings Plan rates come from a ~440 MB file, so they are checked only with --savings-plans.
"""
import gzip
import json
import pathlib
import sys
import urllib.request

HERE = pathlib.Path(__file__).parent
P = json.loads((HERE / "prices.json").read_text())
BASE = "https://pricing.us-east-1.amazonaws.com"
EC2 = ("https://b0.p.awsstatic.com/pricing/2.0/meteredUnitMaps/ec2/USD/current/"
       "ec2-ondemand-without-sec-sel/US%20East%20%28N.%20Virginia%29/Linux/index.json")


def fetch(url):
    req = urllib.request.Request(url, headers={"Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=600) as r:
        raw = r.read()
    return json.loads(gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw)


def offer(service):
    """usagetype -> set of USD unit prices."""
    data = fetch(f"{BASE}/offers/v1.0/aws/{service}/current/us-east-1/index.json")
    out = {}
    for sku, product in data["products"].items():
        usage = product["attributes"].get("usagetype", "")
        for term in data["terms"]["OnDemand"].get(sku, {}).values():
            for dim in term["priceDimensions"].values():
                out.setdefault(usage, set()).add(float(dim["pricePerUnit"]["USD"]))
    return out


failures = []


def check(name, expected, found):
    ok = any(abs(expected - f) < 1e-12 for f in found)
    print(f"{'OK  ' if ok else 'FAIL'} {name}: expected {expected}, AWS has {sorted(found)}")
    if not ok:
        failures.append(name)


lam = offer("AWSLambda")
check("request", P["request"], lam["Lambda-Managed-Instances-Request"])
for _, rate in P["lambda_gbs_arm_tiers"]:
    check("lambda GB-s arm tier", rate, lam["Lambda-GB-Second-ARM"])
check("provisioned concurrency", P["pc_gbs_arm"], lam["Lambda-Provisioned-Concurrency-ARM"])
check("provisioned duration", P["pc_duration_gbs_arm"], lam["Lambda-Provisioned-GB-Second-ARM"])
check("m7g.xlarge management fee", P["m7g_xlarge_management"],
      lam["Lambda-Managed-Instances-m7g.xlarge-Management-Hours"])

vpc = offer("AmazonVPC")
check("endpoint AZ-hour", P["vpc_endpoint_az_hour"], vpc["USE1-VpcEndpoint-Hours"])
check("endpoint per GB", P["vpc_endpoint_gb"], vpc["USE1-VpcEndpoint-Bytes"])

apigw = offer("AmazonApiGateway")
for _, rate in P["apigw_rest_tiers"]:
    check("REST API request tier", rate, apigw["USE1-ApiGatewayRequest"])

ec2 = fetch(EC2)
found = {float(x["price"]) for region in ec2["regions"].values() for x in region.values()
         if x.get("Instance Type") == "m7g.xlarge"}
check("m7g.xlarge on-demand", P["m7g_xlarge_on_demand"], found)

if "--savings-plans" in sys.argv:
    index = fetch(f"{BASE}/savingsPlan/v1.0/aws/AWSComputeSavingsPlan/current/region_index.json")
    url = next(r["versionUrl"] for r in index["regions"] if r["regionCode"] == "us-east-1")
    sp = fetch(BASE + url)
    products = {p["sku"]: p for p in sp["products"]}
    rates = {}
    for term in sp["terms"]["savingsPlan"]:
        product = products[term["sku"]]
        if product["productFamily"] != "ComputeSavingsPlans":
            continue
        key = (term["leaseContractLength"]["duration"], product["attributes"]["purchaseOption"])
        for rate in term["rates"]:
            usage = rate["discountedUsageType"]
            if usage == "Lambda-GB-Second-ARM" or (
                    usage == "BoxUsage:m7g.xlarge" and rate["discountedOperation"] == "RunInstances"):
                rates.setdefault((usage, *key), set()).add(float(rate["discountedRate"]["price"]))
    check("Lambda CSP 1yr", P["lambda_gbs_arm_csp_1yr_no_upfront"],
          rates[("Lambda-GB-Second-ARM", 1, "No Upfront")])
    check("EC2 CSP 1yr", P["m7g_xlarge_compute_sp_1yr_no_upfront"],
          rates[("BoxUsage:m7g.xlarge", 1, "No Upfront")])
    check("EC2 CSP 3yr", P["m7g_xlarge_compute_sp_3yr_all_upfront"],
          rates[("BoxUsage:m7g.xlarge", 3, "All Upfront")])

sys.exit(1 if failures else 0)

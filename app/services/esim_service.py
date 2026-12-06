"""White-Labeled Global Travel & Data eSIM Service for Tgsims.
Handles OAuth2 authentication, catalog synchronization, live eSIM provisioning (LPA & QR),
real-time data usage tracking, top-up packages, lifecycle management (suspend/reactivate/terminate),
and admin pricing/visibility controls without exposing any third-party provider names on the UI.
"""

import os
import re
import time
import uuid
import datetime
import threading
import requests
from typing import Optional, Dict, Any, List, Tuple
from app.config import Config
from app.services.supabase_client import get_supabase_admin


class EsimProviderClient:
    """Low-level OAuth2 REST client for the Global eSIM Connectivity API v3."""

    _token: Optional[str] = None
    _token_expires_at: float = 0.0
    _cached_variants: Optional[List[Dict[str, Any]]] = None
    _cached_variants_time: float = 0.0
    _cached_packages: Optional[List[Dict[str, Any]]] = None
    _cached_packages_time: float = 0.0
    _cached_country_packages: Dict[str, List[Dict[str, Any]]] = {}

    # Live Production Global Plan References (252 Countries) by GB tier
    LIVE_GLOBAL_PLAN_REFS: Dict[int, str] = {
        1: 'CL1DBCXC5VDGLN',
        3: 'CG3M75T0HXDGLN',
        5: 'CIJLPKWS2RDGLN',
        10: 'CQ4O1E3WS1DGLN',
        20: 'C306BID7SGDGLN',
        50: 'SG050GB030DGLN',
    }
    SANDBOX_GLOBAL_PLAN_REFS: Dict[int, str] = {
        1: 'SG001GB030DGLN',
        3: 'SG003GB030DGLN',
        10: 'SG010GB030DGLN',
        50: 'SG050GB030DGLN',
    }

    def __init__(self, client_id: str = None, client_secret: str = None, base_url: str = None):
        new_id = (
            client_id
            or os.getenv('ESIM_CLIENT_ID')
            or getattr(Config, 'ESIM_CLIENT_ID', '')
        ).strip()
        new_secret = (
            client_secret
            or os.getenv('ESIM_CLIENT_SECRET')
            or getattr(Config, 'ESIM_CLIENT_SECRET', '')
        ).strip()
        new_base = (
            base_url
            or os.getenv('ESIM_API_BASE_URL')
            or getattr(Config, 'ESIM_API_BASE_URL', 'https://connect.firsty.app/api/v3')
        ).strip().rstrip('/')

        # Invalidate cached token if credentials or base URL changed
        if getattr(EsimProviderClient, '_last_base_url', None) != new_base or getattr(EsimProviderClient, '_last_client_id', None) != new_id:
            EsimProviderClient._token = None
            EsimProviderClient._token_expires_at = 0.0
            EsimProviderClient._cached_variants = None
            EsimProviderClient._cached_packages = None
            EsimProviderClient._cached_country_packages = {}
            EsimProviderClient._last_base_url = new_base
            EsimProviderClient._last_client_id = new_id

        self.client_id = new_id
        self.client_secret = new_secret
        self.base_url = new_base

    @property
    def is_configured(self) -> bool:
        return bool(self.client_id and self.client_secret and self.base_url)

    @property
    def is_sandbox(self) -> bool:
        return '.test.' in self.base_url or 'sandbox' in self.base_url.lower()

    def get_access_token(self, force_refresh: bool = False) -> Optional[str]:
        """Obtains and caches OAuth2 client_credentials JWT token."""
        if not self.is_configured:
            return None

        now = time.time()
        if not force_refresh and EsimProviderClient._token and now < (EsimProviderClient._token_expires_at - 60):
            return EsimProviderClient._token

        try:
            url = f"{self.base_url}/auth/token"
            resp = requests.post(
                url,
                data={
                    'client_id': self.client_id,
                    'client_secret': self.client_secret,
                    'grant_type': 'client_credentials'
                },
                headers={'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'},
                timeout=12
            )
            if resp.status_code == 200:
                data = resp.json()
                token = data.get('access_token')
                expires_in = int(data.get('expires_in') or 3600)
                if token:
                    EsimProviderClient._token = token
                    EsimProviderClient._token_expires_at = now + expires_in
                    return token
            print(f"[EsimProviderClient] Auth token status {resp.status_code}")
        except Exception as e:
            print(f"[EsimProviderClient] Auth token error: {e}")
        return None

    def _headers(self, idempotency_key: str = None, force_refresh: bool = False) -> Dict[str, str]:
        token = self.get_access_token(force_refresh=force_refresh)
        hdrs = {
            'Accept': 'application/json',
            'Content-Type': 'application/json'
        }
        if token:
            hdrs['Authorization'] = f"Bearer {token}"
        if idempotency_key:
            hdrs['Idempotency-Key'] = idempotency_key
        return hdrs

    def _request(self, method: str, path: str, json_body: dict = None, params: dict = None, idempotency_key: str = None) -> Tuple[int, Dict[str, Any]]:
        if not self.is_configured:
            return 503, {'error': 'eSIM gateway credentials not configured'}

        url = f"{self.base_url}/{path.lstrip('/')}"
        for attempt in range(2):
            try:
                hdrs = self._headers(idempotency_key=idempotency_key, force_refresh=(attempt == 1))
                resp = requests.request(
                    method=method.upper(),
                    url=url,
                    headers=hdrs,
                    json=json_body,
                    params=params,
                    timeout=18
                )
                if resp.status_code == 401 and attempt == 0:
                    continue
                try:
                    payload = resp.json() if resp.content else {}
                except Exception:
                    payload = {'raw': resp.text}
                return resp.status_code, payload
            except Exception as e:
                if attempt == 1:
                    return 500, {'error': str(e)}
        return 500, {'error': 'Gateway request failed'}

    def get_client_info(self) -> Dict[str, Any]:
        """Fetches white-labeled connectivity gateway status, profile capacity, and prepaid carrier balance."""
        from app.services.settings_service import SettingsService
        rate = SettingsService.get_usd_ngn_rate()
        bal_usd = EsimService.get_carrier_balance_usd()

        code, data = self._request('GET', '/management/client')
        if code == 200 and isinstance(data.get('data'), dict):
            c_data = data['data']
            # If the upstream API ever includes a live numeric balance field, sync it
            for b_key in ('balance', 'prepaidBalance', 'creditBalance', 'availableBalance', 'walletBalance'):
                raw_b = c_data.get(b_key)
                if isinstance(raw_b, (int, float)):
                    bal_usd = round(float(raw_b), 2)
                    break
                elif isinstance(raw_b, dict) and raw_b.get('amount') is not None:
                    try:
                        bal_usd = round(float(raw_b['amount']), 2)
                        break
                    except Exception:
                        pass

            p_code, p_data = self._request('GET', '/profiles', params={'limit': 100})
            profiles = p_data.get('data', []) if (p_code == 200 and isinstance(p_data, dict)) else []
            max_profiles = (c_data.get('limits') or {}).get('maxProfiles')
            return {
                'connected': True,
                'account_name': c_data.get('name') or 'Tgsims',
                'client_reference': c_data.get('clientReference') or '',
                'environment': 'Staging / Sandbox Pool' if self.is_sandbox else 'Live Production Network',
                'is_sandbox': self.is_sandbox,
                'billing_mode': 'Prepaid Carrier Balance',
                'balance_usd': bal_usd,
                'balance_ngn': round(bal_usd * rate, 2),
                'active_profiles_count': len(profiles),
                'max_profiles_limit': max_profiles,
                'default_variant': self.get_default_variant()
            }
        return {
            'connected': False,
            'account_name': 'Tgsims',
            'client_reference': '',
            'environment': 'Staging / Sandbox Pool' if self.is_sandbox else 'Live Production Network',
            'is_sandbox': self.is_sandbox,
            'billing_mode': 'Disconnected',
            'balance_usd': bal_usd,
            'balance_ngn': round(bal_usd * rate, 2),
            'active_profiles_count': 0,
            'max_profiles_limit': None,
            'default_variant': 'sandbox' if self.is_sandbox else 'travel_ota'
        }

    def get_variants(self, force_refresh: bool = False) -> List[Dict[str, Any]]:
        now = time.time()
        if not force_refresh and EsimProviderClient._cached_variants is not None and (now - EsimProviderClient._cached_variants_time) < 300:
            return EsimProviderClient._cached_variants

        code, data = self._request('GET', '/catalog/esim-variants')
        if code == 200 and isinstance(data.get('data'), list):
            EsimProviderClient._cached_variants = data['data']
            EsimProviderClient._cached_variants_time = now
            return data['data']
        return EsimProviderClient._cached_variants or []

    def get_default_variant(self) -> str:
        cfg_var = (os.getenv('ESIM_DEFAULT_VARIANT') or getattr(Config, 'ESIM_DEFAULT_VARIANT', '')).strip()
        if cfg_var:
            return cfg_var
        variants = self.get_variants()
        for v in variants:
            if v.get('default') and v.get('type') == 'esim':
                return v.get('esimVariant')
        for v in variants:
            if v.get('type') == 'esim' and v.get('esimVariant'):
                return v.get('esimVariant')
        return 'sandbox' if self.is_sandbox else 'travel_ota'

    def get_country_packages(self, country_code: str) -> List[Dict[str, Any]]:
        """Fetches available single-country packages for a specific 2-letter ISO country code."""
        cc = (country_code or '').strip().upper()
        if not cc or len(cc) != 2:
            return []
        if cc in EsimProviderClient._cached_country_packages:
            return EsimProviderClient._cached_country_packages[cc]

        code, data = self._request('GET', '/catalog/packages', params={'countryCode': cc, 'limit': 30})
        if code == 200 and isinstance(data.get('data'), list):
            EsimProviderClient._cached_country_packages[cc] = data['data']
            return data['data']
        return []

    def resolve_live_plan_reference(self, plan_reference: str, country_code: str = None, data_gb: float = None) -> str:
        """Resolves a catalog tier plan_reference to the exact live production planReference
        for either a specific destination country (e.g., SC001GB030DUSN for US 1GB) or Global (252 countries).
        """
        raw_ref = (plan_reference or '').strip()
        gb_int = int(round(float(data_gb))) if data_gb else None
        if not gb_int:
            m = re.search(r'(\d{3})GB', raw_ref.upper())
            if m:
                gb_int = int(m.group(1))
            else:
                gb_int = 1

        if self.is_sandbox:
            return self.SANDBOX_GLOBAL_PLAN_REFS.get(gb_int, raw_ref or 'SG001GB030DGLN')

        cc = (country_code or '').strip().upper()
        # For a specific 2-letter country (e.g. US, GB, CA, NG, DE, FR, TR, AE, ZA, GH, KE), prefer the country-specific plan
        if len(cc) == 2 and cc not in ('EU', 'GL'):
            c_pkgs = self.get_country_packages(cc)
            target_mb = gb_int * 1024
            for p in c_pkgs:
                cap = int(p.get('capacityMb') or (p.get('allowance') or {}).get('count') or 0)
                if cap == target_mb and p.get('planReference'):
                    return p['planReference']
            # Direct standard pattern fallback: SC{gb:03d}GB030D{CC}N
            if gb_int in (1, 3, 5, 10, 20, 50):
                return f"SC{gb_int:03d}GB030D{cc}N"

        # Global or Regional (Europe / Worldwide) 252-country plan reference
        if raw_ref in self.LIVE_GLOBAL_PLAN_REFS.values():
            return raw_ref
        return self.LIVE_GLOBAL_PLAN_REFS.get(gb_int, 'CL1DBCXC5VDGLN')

    def get_catalog_packages(self, force_refresh: bool = False) -> List[Dict[str, Any]]:
        """Returns the canonical data package tiers from the carrier gateway."""
        now = time.time()
        if not force_refresh and EsimProviderClient._cached_packages is not None and (now - EsimProviderClient._cached_packages_time) < 120:
            return EsimProviderClient._cached_packages

        if self.is_sandbox:
            code, data = self._request('GET', '/catalog/packages', params={'limit': 100})
            if code == 200 and isinstance(data.get('data'), list):
                EsimProviderClient._cached_packages = data['data']
                EsimProviderClient._cached_packages_time = now
                return data['data']
            return EsimProviderClient._cached_packages or []

        # In live production, query US tiers to discover the active GB sizes (1GB, 3GB, 5GB, 10GB, 20GB, 50GB)
        us_pkgs = self.get_country_packages('US')
        if us_pkgs:
            canonical = []
            for p in sorted(us_pkgs, key=lambda x: int(x.get('capacityMb') or 0)):
                cap_mb = int(p.get('capacityMb') or 1024)
                gb_int = max(1, int(round(cap_mb / 1024.0)))
                # Keep canonical plan_reference aligned with our existing DB keys where applicable
                canon_ref = f"SG{gb_int:03d}GB030DGLN"
                canonical.append({
                    'planReference': canon_ref,
                    'liveGlobalReference': self.LIVE_GLOBAL_PLAN_REFS.get(gb_int, canon_ref),
                    'name': f"{gb_int} GB • 30 Days",
                    'type': 'data',
                    'capacityMb': cap_mb,
                    'speedKbps': int(p.get('speedKbps') or 100000),
                    'validity': p.get('validity') or {'unit': 'day', 'count': 30},
                    'coverage': {'regionName': 'Global (130+ Countries)', 'countryCodes': []}
                })
            EsimProviderClient._cached_packages = canonical
            EsimProviderClient._cached_packages_time = now
            return canonical
        return EsimProviderClient._cached_packages or []

    def order_esim(
        self,
        plan_reference: str,
        order_reference: str,
        esim_variant: str = None,
        country_code: str = None,
        data_gb: float = None
    ) -> Dict[str, Any]:
        """Provisions a brand-new eSIM profile and attaches the requested data package."""
        variant = esim_variant or self.get_default_variant()
        resolved_plan_ref = self.resolve_live_plan_reference(
            plan_reference=plan_reference,
            country_code=country_code,
            data_gb=data_gb
        )
        payload = {
            'externalProfileId': order_reference,
            'esimVariant': variant,
            'communicationLanguageCode': 'en',
            'packages': [
                {
                    'planReference': resolved_plan_ref,
                    'externalTransactionId': order_reference
                }
            ]
        }
        code, data = self._request('POST', '/esims', json_body=payload, idempotency_key=str(uuid.uuid4()))
        if code in (200, 201) and isinstance(data.get('data'), dict):
            return {'success': True, 'data': data['data'], 'resolved_plan_reference': resolved_plan_ref}

        # If sandbox test account reaches its 25-profile limit, reuse an active sandbox profile and attach package
        err_text = str(data).lower()
        if self.is_sandbox and ('limit' in err_text or 'max' in err_text or code in (400, 403, 409, 422)):
            p_code, p_data = self._request('GET', '/profiles', params={'limit': 20})
            profiles = p_data.get('data', []) if (p_code == 200 and isinstance(p_data, dict)) else []
            for prof in profiles:
                p_ref = prof.get('profileReference')
                esim_obj = prof.get('esim') or {}
                e_ref = esim_obj.get('esimReference')
                if p_ref and e_ref and esim_obj.get('lifecycleStatus') == 'active':
                    pkg_res = self.order_package_for_esim(p_ref, e_ref, plan_reference, order_reference)
                    det_code, det_data = self._request('GET', f"/profiles/{p_ref}/esims/{e_ref}")
                    if det_code == 200 and isinstance(det_data.get('data'), dict):
                        combined = dict(det_data['data'])
                        if pkg_res.get('success') and pkg_res.get('data'):
                            combined['packages'] = [pkg_res['data']]
                        return {'success': True, 'data': combined}

        return {
            'success': False,
            'status_code': code,
            'message': 'Unable to provision eSIM profile at this moment. Please try again shortly.'
        }

    def order_package_for_esim(self, profile_reference: str, esim_reference: str, plan_reference: str, transaction_id: str = None) -> Dict[str, Any]:
        """Adds / tops up a data package onto an existing eSIM profile."""
        tx_id = transaction_id or f"TGS-TOP-{uuid.uuid4().hex[:8].upper()}"
        payload = {
            'planReference': plan_reference,
            'externalTransactionId': tx_id
        }
        code, data = self._request(
            'POST',
            f"/profiles/{profile_reference}/esims/{esim_reference}/packages",
            json_body=payload,
            idempotency_key=str(uuid.uuid4())
        )
        if code in (200, 201) and isinstance(data.get('data'), dict):
            return {'success': True, 'data': data['data']}
        return {'success': False, 'message': 'Unable to attach data package to eSIM.'}

    def get_esim_details(self, profile_reference: str, esim_reference: str) -> Dict[str, Any]:
        code, data = self._request('GET', f"/profiles/{profile_reference}/esims/{esim_reference}")
        if code == 200 and isinstance(data.get('data'), dict):
            return {'success': True, 'data': data['data']}
        return {'success': False}

    def get_esim_usage(self, profile_reference: str, esim_reference: str) -> Dict[str, Any]:
        code, data = self._request('GET', f"/profiles/{profile_reference}/esims/{esim_reference}/usage")
        if code == 200 and isinstance(data.get('data'), dict):
            return {'success': True, 'data': data['data']}
        return {'success': False}

    def get_esim_packages(self, profile_reference: str, esim_reference: str) -> Dict[str, Any]:
        code, data = self._request('GET', f"/profiles/{profile_reference}/esims/{esim_reference}/packages")
        if code == 200 and isinstance(data.get('data'), dict):
            return {'success': True, 'data': data['data']}
        return {'success': False}

    def update_lifecycle(self, profile_reference: str, esim_reference: str, operation: str) -> Dict[str, Any]:
        """Performs suspend, reactivate, terminate, or activate on an eSIM."""
        if operation not in ('suspend', 'reactivate', 'terminate', 'activate'):
            return {'success': False, 'message': 'Invalid lifecycle operation.'}
        code, data = self._request(
            'PATCH',
            f"/profiles/{profile_reference}/esims/{esim_reference}/lifecycle",
            json_body={'operation': operation},
            idempotency_key=str(uuid.uuid4())
        )
        if code in (200, 202, 204):
            return {'success': True, 'data': data.get('data') if isinstance(data, dict) else {}}
        return {'success': False, 'message': f'Unable to {operation} eSIM profile.'}


class EsimService:
    """High-level white-labeled eSIM catalog, pricing, order provisioning, and admin management service."""

    _client: Optional[EsimProviderClient] = None
    _memory_packages: Dict[str, Dict[str, Any]] = {}
    _memory_orders: List[Dict[str, Any]] = []
    _carrier_balance_usd: Optional[float] = None

    # Default wholesale costs (USD) for initial package plans when B2B API catalog omits price
    DEFAULT_WHOLESALE_USD = {
        'SG001GB030DGLN': 3.20,
        'SG003GB030DGLN': 8.90,
        'SG005GB030DGLN': 12.50,
        'SG010GB030DGLN': 22.00,
        'SG020GB030DGLN': 32.00,
        'SG050GB030DGLN': 48.00,
    }

    # White-labeled destination metadata (All covered by the 252-country Global eSIM network)
    DESTINATION_TEMPLATES = [
        {
            'code': 'GLOBAL',
            'name': 'Global (130+ Countries)',
            'region': 'Regional & Global',
            'flag': '🌍',
            'badge': 'Worldwide',
            'networks': 'AT&T • Vodafone • Orange • SoftBank • MTN (5G/LTE)',
            'speed': '4G LTE / 5G High-Speed (100 Mbps)',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'One unified international data eSIM covering 130+ countries across North America, Europe, Asia, Africa, and the Middle East.'
        },
        {
            'code': 'EU',
            'name': 'Europe (39 Countries)',
            'region': 'Regional & Global',
            'flag': '🇪🇺',
            'badge': 'Euro Pass',
            'networks': 'Vodafone • Orange • Deutsche Telekom • O2 (5G)',
            'speed': '5G / 4G LTE High-Speed',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'Seamless high-speed 5G roaming across 39 European countries including UK, Germany, France, Spain, Italy, and Netherlands.'
        },
        {
            'code': 'AFRICA',
            'name': 'Africa Regional Pass (35+ Countries)',
            'region': 'Regional & Global',
            'flag': '🌍',
            'badge': 'Africa Pass',
            'networks': 'MTN • Vodacom • Airtel • Safaricom • Orange (4G/5G)',
            'speed': '4G LTE / 5G High-Speed',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'Multi-country African data roaming covering Nigeria, South Africa, Ghana, Kenya, Egypt, Morocco, Tanzania, Uganda, Senegal, and more.'
        },
        {
            'code': 'ASIA',
            'name': 'Asia-Pacific Regional Pass (25+ Countries)',
            'region': 'Regional & Global',
            'flag': '🌏',
            'badge': 'Asia Pass',
            'networks': 'SoftBank • Singtel • AIS • China Mobile • Telstra (5G)',
            'speed': '5G / 4G LTE High-Speed',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'Unified Asia-Pacific data pass covering Japan, China, South Korea, Singapore, Thailand, Malaysia, Indonesia, India, Australia, and Hong Kong.'
        },
        {
            'code': 'AMERICAS',
            'name': 'North & Latin America Pass (22+ Countries)',
            'region': 'Regional & Global',
            'flag': '🌎',
            'badge': 'Americas Pass',
            'networks': 'AT&T • T-Mobile • Rogers • Claro • Vivo (5G/4G)',
            'speed': '5G / 4G LTE High-Speed',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'Seamless data roaming across the United States, Canada, Mexico, Brazil, Argentina, Colombia, Chile, Peru, and Costa Rica.'
        },
        {
            'code': 'MENA',
            'name': 'Middle East Regional Pass (12+ Countries)',
            'region': 'Regional & Global',
            'flag': '🕌',
            'badge': 'Middle East',
            'networks': 'Etisalat (e&) • STC • Ooredoo • Zain • Turkcell (5G)',
            'speed': '5G / 4G LTE High-Speed',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'High-speed 5G data across the UAE (Dubai), Saudi Arabia, Qatar, Kuwait, Bahrain, Oman, Jordan, Turkey, and Egypt.'
        },
        {
            'code': 'US',
            'name': 'United States',
            'region': 'Popular Countries',
            'flag': '🇺🇸',
            'badge': '5G Direct',
            'networks': 'AT&T Mobility • Verizon Wireless • T-Mobile 5G',
            'speed': '5G Ultra Wideband / 4G LTE',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'High-priority domestic US data eSIM with multi-carrier automatic switching across tier-1 US 5G towers.'
        },
        {
            'code': 'GB',
            'name': 'United Kingdom',
            'region': 'Popular Countries',
            'flag': '🇬🇧',
            'badge': '5G UK',
            'networks': 'Vodafone UK • O2 • EE • Three (5G)',
            'speed': '5G / 4G LTE High-Speed',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'Fast UK cellular data across England, Scotland, Wales, and Northern Ireland on tier-1 5G networks.'
        },
        {
            'code': 'NG',
            'name': 'Nigeria',
            'region': 'Popular Countries',
            'flag': '🇳🇬',
            'badge': 'Local Data',
            'networks': 'MTN Nigeria • Airtel • Glo Mobile (4G/5G)',
            'speed': '4G LTE / 5G High-Speed',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'Instant Nigerian eSIM data profile with automatic connection to high-speed local towers nationwide.'
        },
        {
            'code': 'CA',
            'name': 'Canada',
            'region': 'Popular Countries',
            'flag': '🇨🇦',
            'badge': '5G Canada',
            'networks': 'Rogers • Bell • Telus (5G)',
            'speed': '5G / 4G LTE High-Speed',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'Reliable Canadian travel and business data eSIM backed by Rogers, Bell, and Telus nationwide coverage.'
        },
        {
            'code': 'AE',
            'name': 'United Arab Emirates (Dubai)',
            'region': 'Popular Countries',
            'flag': '🇦🇪',
            'badge': 'UAE 5G',
            'networks': 'Etisalat (e&) • Du (5G)',
            'speed': '5G / 4G LTE High-Speed',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'Instant 5G travel eSIM for Dubai, Abu Dhabi, and across the UAE on Etisalat and Du networks.'
        },
        {
            'code': 'TR',
            'name': 'Turkey',
            'region': 'Popular Countries',
            'flag': '🇹🇷',
            'badge': 'Tourist Pick',
            'networks': 'Turkcell • Türk Telekom • Vodafone TR',
            'speed': '4.5G LTE / 5G High-Speed',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'High-speed coverage across Istanbul, Antalya, Cappadocia, and all of Turkey via Turkcell & Vodafone.'
        },
        {
            'code': 'DE',
            'name': 'Germany',
            'region': 'Popular Countries',
            'flag': '🇩🇪',
            'badge': '5G DE',
            'networks': 'Deutsche Telekom • Vodafone DE • O2 (5G)',
            'speed': '5G / 4G LTE High-Speed',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'Premium German 5G/LTE data eSIM with nationwide coverage across Berlin, Munich, Frankfurt, and Hamburg.'
        },
        {
            'code': 'FR',
            'name': 'France',
            'region': 'Popular Countries',
            'flag': '🇫🇷',
            'badge': '5G France',
            'networks': 'Orange France • SFR • Bouygues (5G)',
            'speed': '5G / 4G LTE High-Speed',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'High-speed 5G data across Paris and all regions of France on Orange and Bouygues Telecom.'
        },
        {
            'code': 'ZA',
            'name': 'South Africa',
            'region': 'Popular Countries',
            'flag': '🇿🇦',
            'badge': 'Africa Hub',
            'networks': 'Vodacom • MTN SA (5G/LTE)',
            'speed': '5G / 4G LTE High-Speed',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'Fast cellular data across Johannesburg, Cape Town, Durban, and nationwide via Vodacom and MTN.'
        },
        {
            'code': 'JP',
            'name': 'Japan',
            'region': 'Popular Countries',
            'flag': '🇯🇵',
            'badge': '5G Asia',
            'networks': 'NTT Docomo • SoftBank • KDDI (5G)',
            'speed': '5G / 4G LTE High-Speed',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'Ultra-fast Japanese 5G data eSIM covering Tokyo, Osaka, Kyoto, and Hokkaido.'
        },
        {
            'code': 'GH',
            'name': 'Ghana',
            'region': 'Popular Countries',
            'flag': '🇬🇭',
            'badge': 'West Africa',
            'networks': 'MTN Ghana • Telecel GH (4G LTE)',
            'speed': '4G LTE High-Speed',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'High-speed 4G data across Accra, Kumasi, and nationwide in Ghana.'
        },
        {
            'code': 'KE',
            'name': 'Kenya',
            'region': 'Popular Countries',
            'flag': '🇰🇪',
            'badge': 'East Africa',
            'networks': 'Safaricom • Airtel Kenya (5G/4G)',
            'speed': '5G / 4G LTE High-Speed',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'Reliable high-speed mobile data across Nairobi, Mombasa, and nationwide in Kenya.'
        }
    ]

    # Complete dictionary of all 160 individual countries supported by the live production carrier catalog
    LIVE_SUPPORTED_COUNTRIES: Dict[str, str] = {
        'AD': 'Andorra', 'AE': 'United Arab Emirates (Dubai)', 'AL': 'Albania', 'AM': 'Armenia',
        'AN': 'Netherlands Antilles', 'AR': 'Argentina', 'AT': 'Austria', 'AU': 'Australia',
        'AZ': 'Azerbaijan', 'BA': 'Bosnia & Herzegovina', 'BD': 'Bangladesh', 'BE': 'Belgium',
        'BF': 'Burkina Faso', 'BG': 'Bulgaria', 'BH': 'Bahrain', 'BJ': 'Benin',
        'BN': 'Brunei', 'BO': 'Bolivia', 'BR': 'Brazil', 'BS': 'Bahamas',
        'BW': 'Botswana', 'BZ': 'Belize', 'CA': 'Canada', 'CD': 'Congo (DRC)',
        'CF': 'Central African Republic', 'CG': 'Republic of the Congo', 'CH': 'Switzerland', 'CI': 'Ivory Coast',
        'CL': 'Chile', 'CM': 'Cameroon', 'CN': 'China', 'CO': 'Colombia',
        'CR': 'Costa Rica', 'CU': 'Cuba', 'CY': 'Cyprus', 'CZ': 'Czech Republic',
        'DE': 'Germany', 'DK': 'Denmark', 'DO': 'Dominican Republic', 'DZ': 'Algeria',
        'EC': 'Ecuador', 'EE': 'Estonia', 'EG': 'Egypt', 'ES': 'Spain',
        'FI': 'Finland', 'FJ': 'Fiji', 'FO': 'Faroe Islands', 'FR': 'France',
        'GA': 'Gabon', 'GB': 'United Kingdom', 'GE': 'Georgia', 'GF': 'French Guiana',
        'GG': 'Guernsey', 'GH': 'Ghana', 'GI': 'Gibraltar', 'GL': 'Greenland',
        'GM': 'Gambia', 'GN': 'Guinea', 'GR': 'Greece', 'GT': 'Guatemala',
        'GU': 'Guam', 'GW': 'Guinea-Bissau', 'GY': 'Guyana', 'HK': 'Hong Kong',
        'HN': 'Honduras', 'HR': 'Croatia', 'HT': 'Haiti', 'HU': 'Hungary',
        'ID': 'Indonesia', 'IE': 'Ireland', 'IL': 'Israel', 'IM': 'Isle of Man',
        'IN': 'India', 'IS': 'Iceland', 'IT': 'Italy', 'JE': 'Jersey',
        'JM': 'Jamaica', 'JO': 'Jordan', 'JP': 'Japan', 'KE': 'Kenya',
        'KG': 'Kyrgyzstan', 'KH': 'Cambodia', 'KR': 'South Korea', 'KW': 'Kuwait',
        'KZ': 'Kazakhstan', 'LA': 'Laos', 'LI': 'Liechtenstein', 'LK': 'Sri Lanka',
        'LR': 'Liberia', 'LS': 'Lesotho', 'LT': 'Lithuania', 'LU': 'Luxembourg',
        'LV': 'Latvia', 'MA': 'Morocco', 'MC': 'Monaco', 'MD': 'Moldova',
        'ME': 'Montenegro', 'MG': 'Madagascar', 'MK': 'North Macedonia', 'ML': 'Mali',
        'MN': 'Mongolia', 'MO': 'Macau', 'MR': 'Mauritania', 'MT': 'Malta',
        'MU': 'Mauritius', 'MV': 'Maldives', 'MW': 'Malawi', 'MX': 'Mexico',
        'MY': 'Malaysia', 'MZ': 'Mozambique', 'NA': 'Namibia', 'NC': 'New Caledonia',
        'NE': 'Niger', 'NG': 'Nigeria', 'NI': 'Nicaragua', 'NL': 'Netherlands',
        'NO': 'Norway', 'NP': 'Nepal', 'NZ': 'New Zealand', 'OM': 'Oman',
        'PA': 'Panama', 'PE': 'Peru', 'PF': 'French Polynesia', 'PH': 'Philippines',
        'PK': 'Pakistan', 'PL': 'Poland', 'PR': 'Puerto Rico', 'PT': 'Portugal',
        'PY': 'Paraguay', 'QA': 'Qatar', 'RE': 'Réunion', 'RO': 'Romania',
        'RS': 'Serbia', 'RU': 'Russia', 'RW': 'Rwanda', 'SA': 'Saudi Arabia',
        'SC': 'Seychelles', 'SE': 'Sweden', 'SG': 'Singapore', 'SI': 'Slovenia',
        'SK': 'Slovakia', 'SN': 'Senegal', 'SR': 'Suriname', 'SV': 'El Salvador',
        'SZ': 'Eswatini', 'TD': 'Chad', 'TH': 'Thailand', 'TJ': 'Tajikistan',
        'TL': 'East Timor', 'TN': 'Tunisia', 'TR': 'Turkey', 'TW': 'Taiwan',
        'TZ': 'Tanzania', 'UA': 'Ukraine', 'UG': 'Uganda', 'US': 'United States',
        'UY': 'Uruguay', 'UZ': 'Uzbekistan', 'VN': 'Vietnam', 'ZA': 'South Africa'
    }

    @staticmethod
    def _iso2_to_flag(cc: str) -> str:
        """Converts a 2-letter ISO country code into its Unicode flag emoji."""
        code = (cc or '').strip().upper()
        if len(code) != 2 or not code.isalpha():
            return '🌍'
        if code == 'AN':
            return '🇨🇼'
        return chr(127397 + ord(code[0])) + chr(127397 + ord(code[1]))

    @classmethod
    def get_all_destinations(cls) -> List[Dict[str, Any]]:
        """Returns the full list of all 166 available destinations:
        - 6 Regional & Global multi-country passes
        - 12 Featured Popular Countries first
        - All remaining 148 countries from the live API sorted A-Z
        """
        featured = list(cls.DESTINATION_TEMPLATES)
        seen_codes = {d['code'].upper() for d in featured}

        extra_countries = []
        for cc, cname in sorted(cls.LIVE_SUPPORTED_COUNTRIES.items(), key=lambda kv: kv[1]):
            if cc.upper() in seen_codes:
                continue
            extra_countries.append({
                'code': cc.upper(),
                'name': cname,
                'region': 'Popular Countries',
                'flag': cls._iso2_to_flag(cc),
                'badge': f'{cc.upper()} 4G/5G',
                'networks': f'{cname} Tier-1 4G LTE / 5G Partner Networks',
                'speed': '4G LTE / 5G High-Speed',
                'hotspot': 'Allowed (Unlimited Tethering)',
                'description': f'Instant {cname} travel & local data eSIM with automatic connection to top national 4G/5G cellular towers.'
            })
        return featured + extra_countries

    _locks_guard = threading.Lock()
    _user_purchase_locks: Dict[str, threading.Lock] = {}

    @classmethod
    def get_client(cls) -> EsimProviderClient:
        if cls._client is None:
            cls._client = EsimProviderClient()
        else:
            # Refresh if env or Config changed
            cur_id = (os.getenv('ESIM_CLIENT_ID') or getattr(Config, 'ESIM_CLIENT_ID', '')).strip()
            cur_base = (os.getenv('ESIM_API_BASE_URL') or getattr(Config, 'ESIM_API_BASE_URL', '')).strip().rstrip('/')
            if cur_id != cls._client.client_id or cur_base != cls._client.base_url:
                cls._client = EsimProviderClient()
        return cls._client

    @classmethod
    def get_carrier_balance_usd(cls) -> float:
        """Returns the current tracked prepaid balance ($ USD) in the live eSIM carrier account."""
        if cls._carrier_balance_usd is not None:
            return round(float(cls._carrier_balance_usd), 2)

        admin = get_supabase_admin()
        if admin:
            try:
                res = admin.table('service_price_overrides')\
                    .select('override_price_usd')\
                    .eq('service_code', '__esim_carrier_balance__')\
                    .limit(1)\
                    .execute()
                if res.data and res.data[0].get('override_price_usd') is not None:
                    cls._carrier_balance_usd = round(float(res.data[0]['override_price_usd']), 2)
                    return cls._carrier_balance_usd
            except Exception:
                pass

        # Default to $5.00 funded balance and persist it
        cls._carrier_balance_usd = 5.00
        cls.set_carrier_balance_usd(5.00)
        return 5.00

    @classmethod
    def set_carrier_balance_usd(cls, amount_usd: float) -> bool:
        """Sets/syncs the prepaid carrier balance ($ USD) displayed in the Admin panel."""
        val = round(max(0.0, float(amount_usd or 0.0)), 2)
        cls._carrier_balance_usd = val
        admin = get_supabase_admin()
        if admin:
            try:
                from app.services.settings_service import SettingsService
                rate = SettingsService.get_usd_ngn_rate()
                now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
                row = {
                    'service_code': '__esim_carrier_balance__',
                    'service_name': 'eSIM Carrier Prepaid Balance',
                    'provider_type': '5sim',
                    'override_price_usd': val,
                    'override_price_ngn': round(val * rate, 2),
                    'notes': 'Tracked live eSIM carrier account balance ($ USD)',
                    'updated_at': now_iso
                }
                existing = admin.table('service_price_overrides').select('id').eq('service_code', '__esim_carrier_balance__').limit(1).execute()
                if existing.data:
                    admin.table('service_price_overrides').update(row).eq('id', existing.data[0]['id']).execute()
                else:
                    admin.table('service_price_overrides').insert(row).execute()
            except Exception as e:
                print(f"[EsimService] set_carrier_balance_usd DB note: {e}")
        return True

    @classmethod
    def adjust_carrier_balance_usd(cls, delta_usd: float) -> float:
        """Adjusts the tracked carrier balance by delta_usd (e.g. -wholesale_cost when an eSIM is provisioned)."""
        cur = cls.get_carrier_balance_usd()
        new_bal = round(max(0.0, cur + float(delta_usd)), 2)
        cls.set_carrier_balance_usd(new_bal)
        return new_bal

    @staticmethod
    def _clean_white_label_text(text: str) -> str:
        """Removes any third-party brand names from package or server strings."""
        if not text:
            return ''
        cleaned = re.sub(r'(?i)\bfirsty\b', 'Tgsims', str(text)).strip()
        return cleaned

    @staticmethod
    def _parse_lpa_string(lpa: str) -> Tuple[str, str, str]:
        """Splits LPA:1$<smdp>$<matching_id> into (full_lpa, white_labeled_smdp, matching_id)."""
        raw_lpa = (lpa or '').strip()
        if not raw_lpa:
            return '', 'smdp.tgsims.network', ''
        parts = raw_lpa.split('$')
        if len(parts) >= 3 and parts[0].upper().startswith('LPA:'):
            smdp = parts[1].strip()
            act_code = parts[2].strip()
            # Mask any third-party brand in the displayed SM-DP+ hostname while keeping QR intact
            smdp_display = re.sub(r'(?i)firsty\.app', 'esim.tgsims.com', smdp)
            return raw_lpa, smdp_display, act_code
        return raw_lpa, 'smdp.tgsims.network', raw_lpa

    @classmethod
    def get_esim_settings(cls) -> Dict[str, Any]:
        """Returns (esim_markup_percent, esim_min_profit_usd, esim_enabled, esim_maintenance, ngn_rate)."""
        from app.services.settings_service import SettingsService
        settings = SettingsService.get_settings()
        pct = float(settings.get('esim_markup_percent') if settings.get('esim_markup_percent') is not None else 35.0)
        floor = float(settings.get('esim_min_profit_usd') if settings.get('esim_min_profit_usd') is not None else 1.50)
        raw_enabled = settings.get('esim_enabled')
        enabled = True if raw_enabled is None else bool(raw_enabled)
        rate = SettingsService.get_usd_ngn_rate()
        return {
            'esim_markup_percent': pct,
            'esim_min_profit_usd': floor,
            'esim_enabled': enabled,
            'esim_maintenance': (not enabled),
            'ngn_per_usd_rate': rate
        }

    @classmethod
    def get_country_price_overrides(cls) -> List[Dict[str, Any]]:
        """Returns all country-specific eSIM price overrides (service_code starting with 'esim:')."""
        from app.services.settings_service import SettingsService
        rate = SettingsService.get_usd_ngn_rate()
        all_ov = SettingsService.get_price_overrides()
        dest_map = {d['code'].upper(): d for d in cls.get_all_destinations()}
        pkg_map = {p['plan_reference'].upper(): p for p in cls.get_admin_packages()}

        out = []
        for r in all_ov:
            sc = str(r.get('service_code') or '').strip()
            if not sc.lower().startswith('esim:'):
                continue
            parts = sc.split(':')
            if len(parts) < 3:
                continue
            cc = parts[1].upper()
            plan_ref = parts[2].upper()
            dest = dest_map.get(cc, {'name': cc, 'flag': '🌍'})
            pkg = pkg_map.get(plan_ref)
            u_val = round(float(r.get('override_price_usd') or 0.0), 2)
            n_val = round(float(r.get('override_price_ngn') or (u_val * rate)), 2)
            out.append({
                'id': r.get('id'),
                'service_code': sc,
                'country_code': cc,
                'country_name': dest.get('name', cc),
                'flag': dest.get('flag', '🌍'),
                'plan_reference': plan_ref,
                'plan_label': 'All Plans in Country' if plan_ref == 'ALL' else (pkg['plan_name'] if pkg else plan_ref),
                'override_price_usd': u_val,
                'override_price_ngn': n_val,
                'notes': r.get('notes') or ''
            })
        return out

    @classmethod
    def set_country_price_override(cls, country_code: str, plan_reference: str, retail_usd: float = None, retail_ngn: float = None) -> bool:
        """Sets a custom retail price override for a specific country + eSIM package tier (or 'ALL' tiers in that country)."""
        from app.services.settings_service import SettingsService
        cc = (country_code or '').strip().upper()
        pref = (plan_reference or 'ALL').strip().upper()
        if not cc:
            return False
        rate = SettingsService.get_usd_ngn_rate()
        if retail_usd is None and retail_ngn is not None and float(retail_ngn) > 0:
            retail_usd = round(float(retail_ngn) / rate, 4)
        elif retail_ngn is None and retail_usd is not None and float(retail_usd) > 0:
            retail_ngn = round(float(retail_usd) * rate, 2)
        if not retail_usd or float(retail_usd) <= 0:
            return False

        dest = next((d for d in cls.get_all_destinations() if d['code'].upper() == cc), {'name': cc})
        sc = f"esim:{cc.lower()}:{pref.lower()}"
        sname = f"eSIM {dest['name']} ({pref})"
        return SettingsService.set_price_override(
            service_code=sc,
            service_name=sname,
            provider_type='5sim',
            override_price_usd=float(retail_usd),
            override_price_ngn=float(retail_ngn),
            notes=f"Country eSIM override for {dest['name']}"
        )

    @classmethod
    def calculate_plan_retail_price(
        cls,
        wholesale_usd: float,
        custom_usd: Optional[float] = None,
        custom_ngn: Optional[float] = None,
        cfg: Optional[Dict[str, Any]] = None
    ) -> Tuple[float, float, bool]:
        """Returns (retail_usd, retail_ngn, is_custom)."""
        cfg = cfg or cls.get_esim_settings()
        rate = float(cfg.get('ngn_per_usd_rate') or 1600.0)
        pct = float(cfg.get('esim_markup_percent') or 35.0)
        floor = float(cfg.get('esim_min_profit_usd') or 1.50)

        if custom_usd is not None and float(custom_usd) > 0:
            r_usd = round(float(custom_usd), 4)
            r_ngn = round(float(custom_ngn), 2) if (custom_ngn is not None and float(custom_ngn) > 0) else round(r_usd * rate, 2)
            return r_usd, r_ngn, True

        if custom_ngn is not None and float(custom_ngn) > 0:
            r_ngn = round(float(custom_ngn), 2)
            r_usd = round(r_ngn / rate, 4)
            return r_usd, r_ngn, True

        base = max(float(wholesale_usd or 0.0), 0.50)
        profit = max(base * (pct / 100.0), floor) if (pct > 0 or floor > 0) else 0.0
        r_usd = round(base + profit, 2)
        r_ngn = round(r_usd * rate, 2)
        return r_usd, r_ngn, False

    @classmethod
    def sync_packages_from_api(cls) -> Tuple[bool, str, int]:
        """Fetches live package plans from the eSIM connectivity API and upserts them into public.esim_packages."""
        client = cls.get_client()
        raw_pkgs = client.get_catalog_packages(force_refresh=True)
        if not raw_pkgs:
            return False, 'No packages returned from eSIM connectivity gateway.', 0

        admin = get_supabase_admin()
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        count = 0

        # Load existing DB packages to preserve admin wholesale & custom price edits
        existing_map = {}
        if admin:
            try:
                res = admin.table('esim_packages').select('*').execute()
                for row in (res.data or []):
                    existing_map[row['plan_reference']] = row
            except Exception:
                pass

        for p in raw_pkgs:
            plan_ref = (p.get('planReference') or '').strip()
            if not plan_ref:
                continue
            cap_mb = int(p.get('capacityMb') or (p.get('allowance') or {}).get('count') or 1024)
            data_gb = round(cap_mb / 1024.0, 2)
            val_obj = p.get('validity') or {}
            val_days = int(val_obj.get('count') or 30)
            speed_kbps = int(p.get('speedKbps') or 100000)
            cov = p.get('coverage') or {}
            region_name = cov.get('regionName') or 'Global'
            c_codes = cov.get('countryCodes') or []

            gb_str = f"{int(data_gb)} GB" if data_gb == int(data_gb) else f"{data_gb} GB"
            clean_name = f"{gb_str} • {val_days} Days"

            if data_gb <= 1:
                badge = 'Starter'
            elif data_gb <= 3:
                badge = 'Popular'
            elif data_gb <= 10:
                badge = 'Best Value'
            else:
                badge = 'Max Data'

            prev = existing_map.get(plan_ref) or cls._memory_packages.get(plan_ref) or {}
            default_w = cls.DEFAULT_WHOLESALE_USD.get(plan_ref, round(max(data_gb * 2.20, 2.50), 2))
            w_usd = float(prev.get('wholesale_price_usd') if prev.get('wholesale_price_usd') is not None else default_w)

            row_payload = {
                'plan_reference': plan_ref,
                'plan_name': prev.get('plan_name') or clean_name,
                'region_code': 'GLOBAL' if len(c_codes) > 10 else (c_codes[0] if len(c_codes) == 1 else region_name.upper()[:20]),
                'region_name': 'Global (130+ Countries)' if len(c_codes) > 10 else region_name,
                'data_mb': cap_mb,
                'data_gb': data_gb,
                'validity_days': val_days,
                'speed_kbps': speed_kbps,
                'wholesale_price_usd': w_usd,
                'custom_price_usd': prev.get('custom_price_usd'),
                'custom_price_ngn': prev.get('custom_price_ngn'),
                'badge': prev.get('badge') or badge,
                'is_active': bool(prev.get('is_active', True)),
                'country_codes': c_codes,
                'updated_at': now_iso
            }
            cls._memory_packages[plan_ref] = row_payload
            if admin:
                try:
                    admin.table('esim_packages').upsert(row_payload, on_conflict='plan_reference').execute()
                except Exception as e:
                    print(f"[EsimService] DB upsert note (run migration 019 if table missing): {e}")
            count += 1

        return True, f"Successfully synchronized {count} live eSIM data packages from carrier gateway.", count

    @classmethod
    def get_admin_packages(cls, force_sync_if_empty: bool = True) -> List[Dict[str, Any]]:
        """Returns all eSIM packages with wholesale cost, calculated retail price, and override status for Admin Control."""
        cfg = cls.get_esim_settings()
        rate = cfg['ngn_per_usd_rate']
        admin = get_supabase_admin()
        rows = []

        if admin:
            try:
                res = admin.table('esim_packages').select('*').order('data_mb', desc=False).execute()
                rows = res.data or []
            except Exception:
                rows = []

        if not rows and cls._memory_packages:
            rows = sorted(cls._memory_packages.values(), key=lambda x: x.get('data_mb', 0))

        if not rows and force_sync_if_empty:
            cls.sync_packages_from_api()
            if admin:
                try:
                    res = admin.table('esim_packages').select('*').order('data_mb', desc=False).execute()
                    rows = res.data or []
                except Exception:
                    rows = []
            if not rows:
                rows = sorted(cls._memory_packages.values(), key=lambda x: x.get('data_mb', 0))

        # Fallback seed if API is offline
        if not rows:
            rows = [
                {'plan_reference': 'SG001GB030DGLN', 'plan_name': '1 GB • 30 Days',  'region_code': 'GLOBAL', 'region_name': 'Global (130+ Countries)', 'data_mb': 1024,  'data_gb': 1.0,  'validity_days': 30, 'speed_kbps': 100000, 'wholesale_price_usd': 3.20,  'custom_price_usd': None, 'custom_price_ngn': None, 'badge': 'Starter',    'is_active': True, 'country_codes': []},
                {'plan_reference': 'SG003GB030DGLN', 'plan_name': '3 GB • 30 Days',  'region_code': 'GLOBAL', 'region_name': 'Global (130+ Countries)', 'data_mb': 3072,  'data_gb': 3.0,  'validity_days': 30, 'speed_kbps': 100000, 'wholesale_price_usd': 8.90,  'custom_price_usd': None, 'custom_price_ngn': None, 'badge': 'Popular',    'is_active': True, 'country_codes': []},
                {'plan_reference': 'SG010GB030DGLN', 'plan_name': '10 GB • 30 Days', 'region_code': 'GLOBAL', 'region_name': 'Global (130+ Countries)', 'data_mb': 10240, 'data_gb': 10.0, 'validity_days': 30, 'speed_kbps': 100000, 'wholesale_price_usd': 22.00, 'custom_price_usd': None, 'custom_price_ngn': None, 'badge': 'Best Value', 'is_active': True, 'country_codes': []},
                {'plan_reference': 'SG050GB030DGLN', 'plan_name': '50 GB • 30 Days', 'region_code': 'GLOBAL', 'region_name': 'Global (130+ Countries)', 'data_mb': 51200, 'data_gb': 50.0, 'validity_days': 30, 'speed_kbps': 100000, 'wholesale_price_usd': 48.00, 'custom_price_usd': None, 'custom_price_ngn': None, 'badge': 'Max Data',   'is_active': True, 'country_codes': []},
            ]

        enriched = []
        for r in rows:
            item = dict(r)
            w_usd = float(r.get('wholesale_price_usd') or 2.00)
            c_usd = float(r['custom_price_usd']) if r.get('custom_price_usd') is not None else None
            c_ngn = float(r['custom_price_ngn']) if r.get('custom_price_ngn') is not None else None
            r_usd, r_ngn, is_custom = cls.calculate_plan_retail_price(w_usd, c_usd, c_ngn, cfg=cfg)
            item['wholesale_price_usd'] = w_usd
            item['wholesale_price_ngn'] = round(w_usd * rate, 2)
            item['retail_usd'] = r_usd
            item['retail_ngn'] = r_ngn
            item['profit_usd'] = round(r_usd - w_usd, 2)
            item['is_custom'] = is_custom
            item['formatted_usd'] = f"${r_usd:.2f}"
            item['formatted_ngn'] = f"₦{r_ngn:,.2f}"
            dg = float(item.get('data_gb') or round(int(item.get('data_mb') or 1024) / 1024.0, 2))
            item['data_gb_label'] = f"{int(dg)} GB" if dg == int(dg) else f"{dg} GB"
            c_codes = item.get('country_codes') or []
            item['countries_count'] = len(c_codes) if c_codes else 130
            enriched.append(item)
        return enriched

    @classmethod
    def update_package_pricing(
        cls,
        plan_reference: str,
        wholesale_price_usd: Optional[float] = None,
        custom_price_usd: Optional[float] = None,
        custom_price_ngn: Optional[float] = None,
        is_active: Optional[bool] = None,
        clear_custom: bool = False
    ) -> bool:
        """Updates wholesale price, custom selling price (USD/NGN), or active state for an eSIM plan."""
        plan_ref = (plan_reference or '').strip()
        if not plan_ref:
            return False

        pkgs = cls.get_admin_packages(force_sync_if_empty=True)
        target = next((p for p in pkgs if p['plan_reference'] == plan_ref), None)
        if not target:
            return False

        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        w_usd = round(float(wholesale_price_usd), 4) if (wholesale_price_usd is not None and wholesale_price_usd > 0) else float(target['wholesale_price_usd'])
        if clear_custom:
            c_usd = None
            c_ngn = None
        else:
            c_usd = round(float(custom_price_usd), 4) if (custom_price_usd is not None and custom_price_usd > 0) else None
            c_ngn = round(float(custom_price_ngn), 2) if (custom_price_ngn is not None and custom_price_ngn > 0) else None

        act = bool(is_active) if is_active is not None else bool(target.get('is_active', True))

        updated_row = {
            'plan_reference': plan_ref,
            'plan_name': target['plan_name'],
            'region_code': target.get('region_code', 'GLOBAL'),
            'region_name': target.get('region_name', 'Global (130+ Countries)'),
            'data_mb': int(target.get('data_mb', 1024)),
            'data_gb': float(target.get('data_gb', 1.0)),
            'validity_days': int(target.get('validity_days', 30)),
            'speed_kbps': int(target.get('speed_kbps', 100000)),
            'wholesale_price_usd': w_usd,
            'custom_price_usd': c_usd,
            'custom_price_ngn': c_ngn,
            'badge': target.get('badge', '4G/5G Data'),
            'is_active': act,
            'country_codes': target.get('country_codes', []),
            'updated_at': now_iso
        }
        cls._memory_packages[plan_ref] = updated_row

        admin = get_supabase_admin()
        if admin:
            try:
                admin.table('esim_packages').upsert(updated_row, on_conflict='plan_reference').execute()
            except Exception as e:
                print(f"[EsimService] update_package_pricing DB note: {e}")
        return True

    @classmethod
    def get_storefront_catalog(cls) -> List[Dict[str, Any]]:
        """Builds the 3-column storefront destination + data package catalog using active eSIM packages
        across all 166 supported countries and regional passes.
        Never exposes wholesale cost or internal provider metadata to the client DOM.
        """
        cfg = cls.get_esim_settings()
        rate = cfg['ngn_per_usd_rate']
        active_pkgs = [p for p in cls.get_admin_packages() if p.get('is_active', True)]
        all_dests = cls.get_all_destinations()
        regional_codes = {'GLOBAL', 'EU', 'AFRICA', 'ASIA', 'AMERICAS', 'MENA'}

        # Load country-specific eSIM overrides map: (cc, plan_ref) -> (usd, ngn)
        ov_map: Dict[Tuple[str, str], Tuple[float, float]] = {}
        for ov in cls.get_country_price_overrides():
            ov_map[(ov['country_code'].upper(), ov['plan_reference'].upper())] = (
                float(ov['override_price_usd']),
                float(ov['override_price_ngn'])
            )

        catalog = []
        for dest in all_dests:
            d_copy = dict(dest)
            dest_code = dest['code'].upper()
            plans = []
            for pkg in active_pkgs:
                c_codes = pkg.get('country_codes') or []
                if dest_code not in regional_codes and c_codes and dest_code not in c_codes:
                    continue
                pref_up = pkg['plan_reference'].upper()
                if (dest_code, pref_up) in ov_map:
                    r_usd, r_ngn = ov_map[(dest_code, pref_up)]
                elif (dest_code, 'ALL') in ov_map:
                    r_usd, r_ngn = ov_map[(dest_code, 'ALL')]
                else:
                    r_usd = round(pkg['retail_usd'], 2)
                    r_ngn = round(pkg['retail_ngn'], 2)

                plans.append({
                    'id': pkg['plan_reference'],
                    'plan_reference': pkg['plan_reference'],
                    'data_gb': pkg['data_gb_label'],
                    'data_mb': pkg['data_mb'],
                    'days': pkg['validity_days'],
                    'label': pkg['plan_name'],
                    'badge': pkg.get('badge') or '4G/5G',
                    'retail_usd': round(r_usd, 2),
                    'retail_ngn': round(r_ngn, 2),
                    'formatted_usd': f"${r_usd:.2f}",
                    'formatted_ngn': f"₦{r_ngn:,.2f}"
                })
            if not plans:
                continue
            d_copy['plans'] = plans
            d_copy['starting_usd'] = min(p['retail_usd'] for p in plans)
            d_copy['starting_ngn'] = min(p['retail_ngn'] for p in plans)
            catalog.append(d_copy)
        return catalog

    @classmethod
    def _get_user_lock(cls, user_id: str) -> threading.Lock:
        with cls._locks_guard:
            lock = cls._user_purchase_locks.get(user_id)
            if lock is None:
                lock = threading.Lock()
                cls._user_purchase_locks[user_id] = lock
            return lock

    @classmethod
    def purchase_esim(cls, user_id: str, country_code: str, plan_id: str, is_admin: bool = False) -> Dict[str, Any]:
        """Purchases and provisions a live eSIM profile via the v3 API with strict anti-tampering,
        per-user concurrency locking, and atomic deduct-first wallet protection.
        """
        from app.services.db_service import DBService
        from app.services.currency_service import format_ngn

        if not user_id or not isinstance(user_id, str):
            return {'success': False, 'message': 'Valid authenticated user account is required.'}

        clean_country = str(country_code or '').strip().upper()
        clean_plan_id = str(plan_id or '').strip().upper()
        if not clean_country or not clean_plan_id:
            return {'success': False, 'message': 'Destination country and data package ID are required.'}

        if not is_admin:
            return {'success': False, 'message': 'Travel eSIM service is currently restricted to administrators.'}

        cfg = cls.get_esim_settings()
        if not cfg['esim_enabled']:
            return {
                'success': False,
                'message': 'Travel eSIM system is currently under maintenance. Please try again shortly.'
            }

        user_lock = cls._get_user_lock(str(user_id))
        if not user_lock.acquire(blocking=False):
            return {
                'success': False,
                'message': 'An eSIM purchase is already being processed for your account. Please wait a moment.'
            }

        try:
            # 1. Server-side lookup of active package & authoritative pricing (never trust client price)
            active_pkgs = [p for p in cls.get_admin_packages() if p.get('is_active', True)]
            pkg = next((p for p in active_pkgs if str(p.get('plan_reference', '')).upper() == clean_plan_id), None)
            if not pkg:
                return {'success': False, 'message': 'Selected eSIM data plan is invalid or no longer active.'}

            all_dests = cls.get_all_destinations()
            dest = next((d for d in all_dests if d['code'].upper() == clean_country), None)
            if not dest:
                return {'success': False, 'message': 'Selected destination country is invalid.'}

            regional_codes = {'GLOBAL', 'EU', 'AFRICA', 'ASIA', 'AMERICAS', 'MENA'}
            c_codes = pkg.get('country_codes') or []
            if clean_country not in regional_codes and c_codes and clean_country not in c_codes:
                return {'success': False, 'message': 'Selected data package does not cover the requested destination.'}

            plan_ref = pkg['plan_reference']
            plan_label = pkg['plan_name']
            retail_usd = round(float(pkg['retail_usd']), 2)
            retail_ngn = round(float(pkg['retail_ngn']), 2)

            # Apply country-specific override if set by admin
            for ov in cls.get_country_price_overrides():
                if ov['country_code'].upper() == clean_country and ov['plan_reference'].upper() in (plan_ref.upper(), 'ALL'):
                    retail_usd = round(float(ov['override_price_usd']), 2)
                    retail_ngn = round(float(ov['override_price_ngn']), 2)
                    if ov['plan_reference'].upper() == plan_ref.upper():
                        break
            wholesale_usd = round(float(pkg.get('wholesale_price_usd') or 0.0), 4)
            profit_usd = round(retail_usd - wholesale_usd, 4)
            ngn_rate = cfg['ngn_per_usd_rate']

            if retail_usd <= 0:
                return {'success': False, 'message': 'Invalid package price configuration.'}

            client = cls.get_client()
            is_sandbox_order = client.is_sandbox

            # 2. Check wallet balance & deduct atomically FIRST before calling carrier API
            wallet = DBService.get_wallet(user_id)
            cur_balance = float(wallet.get('balance', 0.0))
            charge_wallet = True
            if is_admin and is_sandbox_order and cur_balance < retail_usd:
                charge_wallet = False

            if charge_wallet and cur_balance < retail_usd:
                return {
                    'success': False,
                    'message': f"Insufficient wallet balance. You need ${retail_usd:.2f} ({format_ngn(retail_usd, ngn_rate)}) but have ${cur_balance:.2f} ({format_ngn(cur_balance, ngn_rate)}). Please top up your wallet."
                }

            order_ref = f"TGS-ESIM-{uuid.uuid4().hex[:8].upper()}"

            if charge_wallet:
                deduct_res = DBService.deduct_wallet_balance(
                    user_id=user_id,
                    amount=retail_usd,
                    reference=order_ref,
                    description=f"Travel eSIM: {dest['name']} ({plan_label})",
                    metadata={
                        'esim_reference': order_ref,
                        'country_code': dest['code'],
                        'country_name': dest['name'],
                        'plan_reference': plan_ref,
                        'plan_label': plan_label,
                        'price_ngn': retail_ngn
                    }
                )
                if not deduct_res.get('success'):
                    return {'success': False, 'message': deduct_res.get('message', 'Failed to deduct wallet balance.')}

            # 3. Provision live eSIM via v3 API; auto-refund wallet immediately if carrier fails
            api_res = client.order_esim(
                plan_reference=plan_ref,
                order_reference=order_ref,
                country_code=dest['code'],
                data_gb=float(pkg.get('data_gb') or 1.0)
            )
            if not api_res.get('success'):
                if charge_wallet:
                    try:
                        DBService.credit_wallet_balance(
                            user_id=user_id,
                            amount=retail_usd,
                            trans_type='refund',
                            reference=f"REV-{order_ref}",
                            description=f"Automatic reversal for failed eSIM allocation ({order_ref})",
                            metadata={'esim_reference': order_ref, 'reason': 'Carrier allocation failed'}
                        )
                    except Exception as rev_err:
                        print(f"[EsimService] Reversal error for {order_ref}: {rev_err}")
                return {
                    'success': False,
                    'message': api_res.get('message') or 'Unable to allocate eSIM profile right now. Your wallet has not been charged.'
                }

            if not is_sandbox_order and wholesale_usd > 0:
                try:
                    cls.adjust_carrier_balance_usd(-wholesale_usd)
                except Exception:
                    pass

            api_data = api_res['data']
            prof_ref = str(api_data.get('profileReference') or '')
            esim_ref = str(api_data.get('esimReference') or '')
            iccid = str(api_data.get('iccid') or '')
            raw_lpa = str(api_data.get('activationCode') or '')
            lpa_str, smdp_display, act_code = cls._parse_lpa_string(raw_lpa)
            pin1 = str(api_data.get('pin1') or '')
            puk1 = str(api_data.get('puk1') or '')
            pin2 = str(api_data.get('pin2') or '')
            puk2 = str(api_data.get('puk2') or '')
            variant = str(api_data.get('esimVariant') or 'sandbox')
            status_str = str(api_data.get('lifecycleStatus') or 'active').lower()
            msisdns = api_data.get('msisdns') or []
            msisdn = msisdns[0].get('msisdn') if (msisdns and isinstance(msisdns[0], dict)) else None
            pkgs_list = api_data.get('packages') or []
            pkg_ref = pkgs_list[0].get('packageReference') if (pkgs_list and isinstance(pkgs_list[0], dict)) else None

            now_utc = datetime.datetime.now(datetime.timezone.utc)
            days = int(pkg.get('validity_days') or 30)
            exp_dt = now_utc + datetime.timedelta(days=days)
            total_mb = int(pkg.get('data_mb') or 1024)

            order_row = {
                'id': str(uuid.uuid4()),
                'user_id': user_id,
                'esim_reference': order_ref,
                'provider_profile_ref': prof_ref,
                'provider_esim_ref': esim_ref,
                'provider_package_ref': pkg_ref,
                'plan_reference': plan_ref,
                'plan_label': plan_label,
                'country_code': dest['code'],
                'country_name': dest['name'],
                'flag': dest.get('flag', '🌍'),
                'iccid': iccid,
                'lpa_string': lpa_str,
                'smdp_address': smdp_display,
                'activation_code': act_code,
                'pin1': pin1,
                'puk1': puk1,
                'pin2': pin2,
                'puk2': puk2,
                'msisdn': msisdn,
                'esim_variant': variant,
                'data_total_mb': total_mb,
                'data_used_mb': 0.0,
                'data_remaining_mb': float(total_mb),
                'duration_days': days,
                'networks': dest.get('networks', '4G LTE / 5G Global Partner Network'),
                'provider_cost': wholesale_usd,
                'user_cost': retail_usd if charge_wallet else 0.0,
                'user_cost_ngn': retail_ngn if charge_wallet else 0.0,
                'profit_margin': profit_usd if charge_wallet else 0.0,
                'currency': 'USD',
                'status': 'active' if status_str in ('active', 'released') else 'pending',
                'lifecycle_status': status_str,
                'activated_at': now_utc.isoformat(),
                'expires_at': exp_dt.isoformat(),
                'is_sandbox': is_sandbox_order,
                'created_at': now_utc.isoformat(),
                'updated_at': now_utc.isoformat()
            }

            admin = get_supabase_admin()
            saved_in_db = False
            if admin:
                try:
                    ins = admin.table('esim_orders').insert(order_row).execute()
                    if ins.data:
                        order_row = ins.data[0]
                        saved_in_db = True
                except Exception as e:
                    print(f"[EsimService] purchase_esim DB insert note (run migration 019 if table missing): {e}")

            if not saved_in_db:
                cls._memory_orders.insert(0, order_row)

            try:
                DBService.create_user_notification(
                    user_id=user_id,
                    title=f"Travel eSIM Ready: {dest['name']}",
                    message=f"Your {plan_label} data eSIM (ICCID: {iccid}) is ready! Open Travel eSIM to scan your installation QR code.",
                    type="purchase",
                    link="/sims/esim"
                )
            except Exception:
                pass

            ui_order = cls._format_order_for_ui(order_row, include_admin_fields=False)
            msg_suffix = " (Sandbox Test Profile — No Wallet Charge)" if not charge_wallet else ""
            return {
                'success': True,
                'esim': ui_order,
                'message': f"{dest['name']} ({plan_label}) eSIM provisioned! Click 'View QR & Setup' to install.{msg_suffix}"
            }
        finally:
            user_lock.release()

    @classmethod
    def _format_order_for_ui(cls, row: Dict[str, Any], include_admin_fields: bool = False) -> Dict[str, Any]:
        """Formats a database or in-memory eSIM order row for clean white-labeled UI rendering.
        Never exposes wholesale cost or internal provider references to customer endpoints.
        """
        total_mb = float(row.get('data_total_mb') or 1024.0)
        used_mb = float(row.get('data_used_mb') or 0.0)
        rem_mb = max(0.0, total_mb - used_mb)
        total_gb = round(total_mb / 1024.0, 2)
        used_gb = round(used_mb / 1024.0, 2)
        rem_gb = round(rem_mb / 1024.0, 2)
        pct = min(100, int(round((used_mb / total_mb) * 100))) if total_mb > 0 else 0

        raw_lpa = row.get('lpa_string') or ''
        lpa_str, smdp_display, act_code = cls._parse_lpa_string(raw_lpa)
        if row.get('smdp_address'):
            smdp_display = re.sub(r'(?i)firsty\.app', 'esim.tgsims.com', str(row['smdp_address']))
        if row.get('activation_code'):
            act_code = str(row['activation_code'])

        exp_raw = row.get('expires_at') or ''
        exp_display = exp_raw
        if exp_raw:
            try:
                dt = datetime.datetime.fromisoformat(str(exp_raw).replace('Z', '+00:00'))
                exp_display = dt.strftime('%b %d, %Y')
            except Exception:
                exp_display = str(exp_raw)[:10]

        created_raw = row.get('created_at') or ''
        created_display = created_raw
        if created_raw:
            try:
                dt_c = datetime.datetime.fromisoformat(str(created_raw).replace('Z', '+00:00'))
                created_display = dt_c.strftime('%Y-%m-%d %H:%M')
            except Exception:
                created_display = str(created_raw)[:16].replace('T', ' ')

        formatted = {
            'id': row.get('id'),
            'esim_reference': row.get('esim_reference'),
            'plan_reference': row.get('plan_reference'),
            'plan_id': row.get('plan_reference'),
            'plan_label': row.get('plan_label', '1 GB • 30 Days'),
            'country_code': row.get('country_code', 'GLOBAL'),
            'country_name': row.get('country_name', 'Global (130+ Countries)'),
            'flag': row.get('flag', '🌍'),
            'iccid': row.get('iccid', ''),
            'smdp_address': smdp_display,
            'activation_code': act_code,
            'lpa_string': lpa_str,
            'pin1': row.get('pin1') or '',
            'puk1': row.get('puk1') or '',
            'msisdn': row.get('msisdn') or '',
            'apn': 'Automatic (Global 4G/5G Roaming)',
            'data_total_mb': int(total_mb),
            'data_used_mb': round(used_mb, 2),
            'data_remaining_mb': round(rem_mb, 2),
            'data_total_gb': total_gb,
            'data_used_gb': used_gb,
            'data_remaining_gb': rem_gb,
            'data_percent': pct,
            'duration_days': int(row.get('duration_days') or 30),
            'networks': row.get('networks', '4G LTE / 5G Global Partner Network'),
            'user_cost': float(row.get('user_cost') or 0.0),
            'price_usd': float(row.get('user_cost') or 0.0),
            'status': row.get('status', 'active'),
            'lifecycle_status': row.get('lifecycle_status', 'active'),
            'created_at': created_display,
            'expires_at': exp_display
        }

        if include_admin_fields:
            formatted.update({
                'user_id': row.get('user_id'),
                'user_email': row.get('user_email', ''),
                'provider_profile_ref': row.get('provider_profile_ref'),
                'provider_esim_ref': row.get('provider_esim_ref'),
                'provider_cost': float(row.get('provider_cost') or 0.0),
                'is_sandbox': bool(row.get('is_sandbox', False)),
            })
        return formatted

    @classmethod
    def get_user_esims(cls, user_id: str) -> List[Dict[str, Any]]:
        """Fetches all eSIM orders belonging to a specific user."""
        if not user_id:
            return []
        admin = get_supabase_admin()
        rows = []
        if admin:
            try:
                res = admin.table('esim_orders').select('*').eq('user_id', user_id).order('created_at', desc=True).execute()
                rows = res.data or []
            except Exception:
                rows = []

        mem_rows = [o for o in cls._memory_orders if str(o.get('user_id')) == str(user_id)]
        seen_refs = {r.get('esim_reference') for r in rows}
        for mr in mem_rows:
            if mr.get('esim_reference') not in seen_refs:
                rows.append(mr)

        return [cls._format_order_for_ui(r, include_admin_fields=False) for r in rows]

    @classmethod
    def get_all_esims_admin(cls, status_filter: str = 'all', limit: int = 100) -> List[Dict[str, Any]]:
        """Fetches all eSIM orders across the platform for the Admin eSIM Control Center."""
        admin = get_supabase_admin()
        rows = []
        if admin:
            try:
                q = admin.table('esim_orders').select('*').order('created_at', desc=True).limit(limit)
                if status_filter and status_filter != 'all':
                    q = q.eq('status', status_filter)
                res = q.execute()
                rows = res.data or []
            except Exception:
                rows = []

        seen_refs = {r.get('esim_reference') for r in rows}
        for mr in cls._memory_orders:
            if mr.get('esim_reference') not in seen_refs:
                if status_filter == 'all' or mr.get('status') == status_filter:
                    rows.append(mr)

        # Enrich with user email from profiles
        user_ids = list({str(r['user_id']) for r in rows if r.get('user_id')})
        email_map = {}
        if admin and user_ids:
            try:
                p_res = admin.table('profiles').select('id, email, username').in_('id', user_ids).execute()
                for p in (p_res.data or []):
                    email_map[str(p['id'])] = p.get('email') or p.get('username') or ''
            except Exception:
                pass

        out = []
        for r in rows:
            r_copy = dict(r)
            r_copy['user_email'] = email_map.get(str(r.get('user_id')), '')
            out.append(cls._format_order_for_ui(r_copy, include_admin_fields=True))
        return out

    @classmethod
    def refresh_esim_usage(cls, order_id: str, user_id: str = None, is_admin: bool = False) -> Dict[str, Any]:
        """Queries live data usage and lifecycle status from the v3 API and updates the database record."""
        if not is_admin and not user_id:
            return {'success': False, 'message': 'Authentication required.'}

        admin = get_supabase_admin()
        target = None
        if admin:
            try:
                q = admin.table('esim_orders').select('*')
                if not is_admin:
                    q = q.eq('user_id', user_id)
                try:
                    uuid.UUID(str(order_id))
                    q = q.or_(f"id.eq.{order_id},esim_reference.eq.{order_id}")
                except Exception:
                    q = q.eq('esim_reference', str(order_id))
                res = q.limit(1).execute()
                if res.data:
                    target = res.data[0]
            except Exception:
                target = None

        if not target:
            target = next(
                (
                    o for o in cls._memory_orders
                    if (str(o.get('id')) == str(order_id) or str(o.get('esim_reference')) == str(order_id))
                    and (is_admin or str(o.get('user_id')) == str(user_id))
                ),
                None
            )

        if not target:
            return {'success': False, 'message': 'eSIM profile not found or access denied.'}

        if not is_admin and str(target.get('user_id')) != str(user_id):
            return {'success': False, 'message': 'Unauthorized access to this eSIM profile.'}

        prof_ref = target.get('provider_profile_ref')
        esim_ref = target.get('provider_esim_ref')
        client = cls.get_client()

        if prof_ref and esim_ref and client.is_configured:
            u_res = client.get_esim_usage(prof_ref, esim_ref)
            d_res = client.get_esim_details(prof_ref, esim_ref)

            updates = {'updated_at': datetime.datetime.now(datetime.timezone.utc).isoformat()}
            if u_res.get('success') and isinstance(u_res.get('data'), dict):
                totals = (u_res['data'].get('totals') or {}).get('data') or {}
                if totals.get('total') is not None:
                    updates['data_total_mb'] = int(totals['total'])
                if totals.get('used') is not None:
                    updates['data_used_mb'] = float(totals['used'])
                if totals.get('remaining') is not None:
                    updates['data_remaining_mb'] = float(totals['remaining'])

            if d_res.get('success') and isinstance(d_res.get('data'), dict):
                d_info = d_res['data']
                lc = str(d_info.get('lifecycleStatus') or '').lower()
                if lc:
                    updates['lifecycle_status'] = lc
                    if lc == 'suspended':
                        updates['status'] = 'suspended'
                    elif lc == 'terminated':
                        updates['status'] = 'terminated'
                    elif lc == 'active' and target.get('status') not in ('refunded', 'cancelled'):
                        updates['status'] = 'active'

            target.update(updates)
            if admin and target.get('id'):
                try:
                    admin.table('esim_orders').update(updates).eq('id', target['id']).execute()
                except Exception:
                    pass

        return {
            'success': True,
            'esim': cls._format_order_for_ui(target),
            'message': 'Live eSIM usage and network status synchronized.'
        }

    @classmethod
    def manage_esim_lifecycle_admin(cls, order_id: str, operation: str) -> Dict[str, Any]:
        """Admin action: suspend, reactivate, or terminate an eSIM profile on the live carrier network."""
        admin = get_supabase_admin()
        target = None
        if admin:
            try:
                q = admin.table('esim_orders').select('*')
                try:
                    uuid.UUID(str(order_id))
                    q = q.or_(f"id.eq.{order_id},esim_reference.eq.{order_id}")
                except Exception:
                    q = q.eq('esim_reference', str(order_id))
                res = q.limit(1).execute()
                if res.data:
                    target = res.data[0]
            except Exception:
                target = None

        if not target:
            target = next((o for o in cls._memory_orders if str(o.get('id')) == str(order_id) or str(o.get('esim_reference')) == str(order_id)), None)

        if not target:
            return {'success': False, 'message': 'eSIM order not found.'}

        prof_ref = target.get('provider_profile_ref')
        esim_ref = target.get('provider_esim_ref')
        client = cls.get_client()

        if prof_ref and esim_ref and client.is_configured:
            api_res = client.update_lifecycle(prof_ref, esim_ref, operation)
            if not api_res.get('success'):
                return api_res

        new_status = {
            'suspend': 'suspended',
            'reactivate': 'active',
            'activate': 'active',
            'terminate': 'terminated'
        }.get(operation, target.get('status', 'active'))

        updates = {
            'status': new_status,
            'lifecycle_status': new_status,
            'updated_at': datetime.datetime.now(datetime.timezone.utc).isoformat()
        }
        target.update(updates)
        if admin and target.get('id'):
            try:
                admin.table('esim_orders').update(updates).eq('id', target['id']).execute()
            except Exception:
                pass

        return {
            'success': True,
            'status': new_status,
            'message': f"eSIM #{target.get('esim_reference')} lifecycle updated to {new_status.upper()}."
        }

    @classmethod
    def refund_esim_order_admin(cls, order_id: str, reason: str = 'Admin refunded eSIM order') -> Dict[str, Any]:
        """Terminates the eSIM profile on the carrier network and refunds the customer's wallet."""
        from app.services.db_service import DBService
        admin = get_supabase_admin()
        target = None
        if admin:
            try:
                q = admin.table('esim_orders').select('*')
                try:
                    uuid.UUID(str(order_id))
                    q = q.or_(f"id.eq.{order_id},esim_reference.eq.{order_id}")
                except Exception:
                    q = q.eq('esim_reference', str(order_id))
                res = q.limit(1).execute()
                if res.data:
                    target = res.data[0]
            except Exception:
                target = None

        if not target:
            target = next((o for o in cls._memory_orders if str(o.get('id')) == str(order_id) or str(o.get('esim_reference')) == str(order_id)), None)

        if not target:
            return {'success': False, 'message': 'eSIM order not found.'}

        if target.get('status') == 'refunded':
            return {'success': False, 'message': 'This eSIM order has already been refunded.'}

        # Terminate on carrier API
        prof_ref = target.get('provider_profile_ref')
        esim_ref = target.get('provider_esim_ref')
        if prof_ref and esim_ref:
            try:
                cls.get_client().update_lifecycle(prof_ref, esim_ref, 'terminate')
            except Exception:
                pass

        refund_amt = float(target.get('user_cost') or 0.0)
        uid = target.get('user_id')
        if refund_amt > 0 and uid:
            ref_code = f"REF-ESIM-{uuid.uuid4().hex[:8].upper()}"
            credit_res = DBService.credit_wallet_balance(
                user_id=uid,
                amount=refund_amt,
                trans_type='refund',
                reference=ref_code,
                description=f"Refund for Travel eSIM #{target.get('esim_reference')} - {reason}",
                metadata={'esim_reference': target.get('esim_reference'), 'reason': reason}
            )
            if not credit_res.get('success'):
                return {'success': False, 'message': credit_res.get('message', 'Failed to credit user wallet.')}

        updates = {
            'status': 'refunded',
            'lifecycle_status': 'terminated',
            'notes': reason,
            'updated_at': datetime.datetime.now(datetime.timezone.utc).isoformat()
        }
        target.update(updates)
        if admin and target.get('id'):
            try:
                admin.table('esim_orders').update(updates).eq('id', target['id']).execute()
            except Exception:
                pass

        return {
            'success': True,
            'message': f"eSIM #{target.get('esim_reference')} terminated and ${refund_amt:.2f} refunded to customer wallet."
        }

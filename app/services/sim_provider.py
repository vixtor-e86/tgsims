"""Virtual SIM Provider Adapter for Tgsims.
Integrates VirtualSMS.io API with transparent retail markups, slug mapping, error translation,
and complete white-labeling (no third-party provider names disclosed to end users).
"""

import os
import re
import requests
import uuid
import datetime
from typing import Optional, Dict, Any, List
from app.config import Config
from app.services.supabase_client import get_supabase_admin, mock_db


class SMSCodeClient:
    """Low-level HTTP client for SMSCode.gg REST API (v2 USD)."""

    def __init__(self, api_key: str = None, base_url: str = None):
        self.api_key = (
            api_key
            or getattr(Config, 'SMSCODE_API_KEY', '')
            or os.getenv('SMSCODE_API_KEY', '')
            or getattr(Config, 'SIM_PROVIDER_API_KEY', '')
            or os.getenv('SIM_PROVIDER_API_KEY', '')
        ).strip()
        self.base_url = (
            base_url
            or getattr(Config, 'SMSCODE_BASE_URL', 'https://api.smscode.gg/v2')
            or os.getenv('SMSCODE_BASE_URL', 'https://api.smscode.gg/v2')
        ).strip().rstrip('/')
        self._cached_countries = None
        self._cached_services = None

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key and len(self.api_key) > 20)

    def _headers(self) -> dict:
        return {
            'Authorization': f'Bearer {self.api_key}',
            'Content-Type': 'application/json',
            'Accept': 'application/json'
        }

    def get_profile(self) -> dict:
        """Fetch account balance and status."""
        return self.get_balance()

    def get_balance(self) -> dict:
        """Fetch account balance (denominated in USD from v2 API)."""
        if not self.is_configured:
            return {'success': False, 'balance': 0.0, 'message': 'API key not configured'}
        try:
            r = requests.get(f"{self.base_url}/balance", headers=self._headers(), timeout=10)
            if r.status_code == 200:
                data = r.json()
                bal_obj = data.get('data', {}).get('balance', {})
                bal = float(bal_obj.get('amount') if bal_obj.get('amount') is not None else 0.0)
                return {
                    'success': True,
                    'balance': round(bal, 2),
                    'currency': 'USD',
                    'usd_estimate': round(bal, 2),
                    'raw': data
                }
            return {'success': False, 'balance': 0.0, 'message': r.text, 'status_code': r.status_code}
        except Exception as e:
            return {'success': False, 'balance': 0.0, 'message': str(e)}

    def get_countries(self) -> list:
        """Fetch all supported countries."""
        if self._cached_countries:
            return self._cached_countries
        try:
            r = requests.get(f"{self.base_url}/catalog/countries", headers=self._headers(), timeout=15)
            if r.status_code == 200:
                data = r.json().get('data', [])
                self._cached_countries = data
                return data
            return []
        except Exception as e:
            print(f"[SMSCodeClient] get_countries error: {e}")
            return []

    def get_services(self) -> list:
        """Fetch all supported services."""
        if self._cached_services:
            return self._cached_services
        try:
            r = requests.get(f"{self.base_url}/catalog/services", headers=self._headers(), timeout=15)
            if r.status_code == 200:
                data = r.json().get('data', [])
                self._cached_services = data
                return data
            return []
        except Exception as e:
            print(f"[SMSCodeClient] get_services error: {e}")
            return []

    def get_operators(self, country_id: int, platform_id: int) -> list:
        """Fetch operators for a specific country and service. Excludes 'any'."""
        try:
            url = f"{self.base_url}/catalog/operators?country_id={country_id}&platform_id={platform_id}"
            r = requests.get(url, headers=self._headers(), timeout=10)
            if r.status_code == 200:
                ops = r.json().get('data', [])
                return [op for op in ops if op.get('code') != 'any' and op.get('operator_id') is not None]
            return []
        except Exception as e:
            print(f"[SMSCodeClient] get_operators error: {e}")
            return []

    def get_products(self, country_id: int, platform_id: int, operator_id: int = None, limit: int = 500) -> list:
        """Fetch available product tiers for a country + service."""
        try:
            url = f"{self.base_url}/catalog/products?country_id={country_id}&platform_id={platform_id}&limit={limit}"
            if operator_id is not None:
                url += f"&operator_id={operator_id}"
            r = requests.get(url, headers=self._headers(), timeout=10)
            if r.status_code == 200:
                return r.json().get('data', [])
            return []
        except Exception as e:
            print(f"[SMSCodeClient] get_products error: {e}")
            return []

    @staticmethod
    def _format_operator_display_name(raw_code: str, raw_name: str) -> str:
        """Formats carrier operator code/name into a clean user-facing display label."""
        rc = str(raw_code or '').strip().lower()
        rn = str(raw_name or raw_code or 'Carrier Route').strip()
        rnl = rn.lower()
        if 'vodafone' in rc or 'vodafone' in rnl:
            return 'Vodafone'
        if rc == 'ee' or rnl == 'ee':
            return 'EE'
        if 'tmobile' in rc or 't-mobile' in rnl:
            return 'T-Mobile'
        if 'o2' in rc or rnl == 'o2':
            return 'O2'
        if 'three' in rc or rc == '3' or rnl == 'three':
            return 'Three'
        if 'lebara' in rc or 'lebara' in rnl:
            return 'Lebara'
        if 'lyca' in rc or 'lyca' in rnl:
            return 'Lycamobile'
        if 'tesco' in rc or 'tesco' in rnl:
            return 'Tesco Mobile'
        if 'giffgaff' in rc or 'giffgaff' in rnl:
            return 'Giffgaff'
        if 'telekom' in rc or 'telekom' in rnl:
            return 'Telekom'
        if 'ortel' in rc or 'ortel' in rnl:
            return 'Ortel Mobile'
        if 'fonic' in rc or 'fonic' in rnl:
            return 'FONIC'
        if 'kpn' in rc or rnl == 'kpn':
            return 'KPN'
        if 'telkomsel' in rc or 'telkomsel' in rnl:
            return 'Telkomsel'
        if 'indosat' in rc or 'indosat' in rnl:
            return 'Indosat Ooredoo'
        if 'axis' in rc or 'axis' in rnl:
            return 'AXIS'
        if 'smartfren' in rc or 'smartfren' in rnl:
            return 'Smartfren'
        if 'airtel' in rc or 'airtel' in rnl:
            return 'AirTel'
        if 'mtn' in rc or rnl == 'mtn':
            return 'MTN'
        if 'glo' in rc or 'globacom' in rnl:
            return 'Glo'
        if '9mobile' in rc or 'etisalat' in rc:
            return '9mobile'
        if 'orange' in rc or 'orange' in rnl:
            return 'Orange'
        if 'sfr' in rc or rnl == 'sfr':
            return 'SFR'
        if 'bouygues' in rc or 'bouygues' in rnl:
            return 'Bouygues'
        if 'movistar' in rc or 'movistar' in rnl:
            return 'Movistar'
        if 'yoigo' in rc or 'yoigo' in rnl:
            return 'Yoigo'
        if 'claro' in rc or 'claro' in rnl:
            return 'Claro'
        if 'vivo' in rc or 'vivo' in rnl:
            return 'Vivo'
        if rc == 'tim' or rnl == 'tim':
            return 'TIM'
        if 'rogers' in rc or 'rogers' in rnl:
            return 'Rogers'
        if 'bell' in rc or rnl == 'bell':
            return 'Bell'
        if 'telus' in rc or 'telus' in rnl:
            return 'Telus'
        return rn

    def _pick_reliable_tiers_from_products(
        self,
        products: list,
        max_price_usd: float = 1.50,
        secondary_max_price_usd: float = 3.00
    ) -> dict:
        """Given a list of product dicts, sorts by price ascending and selects two reliable tiers:
        - Primary: the most reliable (highest-priced) tier <= max_price_usd ($1.50 max).
        - Secondary: the most reliable (highest-priced) tier <= secondary_max_price_usd ($3.00 max).
        """
        if not products:
            return {'best': None, 'primary': None, 'secondary': None, 'candidates': []}

        in_stock = [
            p for p in products
            if p.get('active', True) is not False and int(p.get('available') or p.get('available_count') or 0) > 0
        ]
        active_pool = in_stock if in_stock else products

        valid_prods = []
        for p in active_pool:
            try:
                amt = float(p.get('price', {}).get('amount') or 0.0)
                if amt > 0:
                    valid_prods.append((amt, p))
            except Exception:
                pass

        if not valid_prods:
            return {'best': None, 'primary': None, 'secondary': None, 'candidates': []}

        valid_prods.sort(key=lambda x: x[0])

        if max_price_usd is None:
            best = valid_prods[-1]
            secondary = valid_prods[-1]
            primary = valid_prods[-2] if len(valid_prods) >= 2 else valid_prods[-1]
            candidates = [p for _, p in reversed(valid_prods)]
            return {
                'best': best,
                'primary': primary,
                'secondary': secondary,
                'candidates': candidates
            }

        sec_cap = secondary_max_price_usd if (secondary_max_price_usd and secondary_max_price_usd >= max_price_usd) else max_price_usd
        under_primary = [(amt, p) for amt, p in valid_prods if amt <= max_price_usd]
        between_caps = [(amt, p) for amt, p in valid_prods if max_price_usd < amt <= sec_cap]
        above_secondary = [(amt, p) for amt, p in valid_prods if amt > sec_cap]

        if under_primary and between_caps:
            # Primary: highest tier <= $1.50; Secondary: highest tier in ($1.50, $3.00]
            primary = under_primary[-1]
            secondary = between_caps[-1]
            best = secondary
            candidates = [p for _, p in reversed(under_primary + between_caps)]
        elif under_primary:
            # All tiers under $3.00 are also <= $1.50
            if len(under_primary) >= 2:
                primary = under_primary[-2]
                secondary = under_primary[-1]
                best = under_primary[-1]
                candidates = [p for _, p in reversed(under_primary)]
            else:
                primary = under_primary[0]
                best = under_primary[0]
                if above_secondary:
                    secondary = above_secondary[0]
                    candidates = [primary[1], secondary[1]]
                else:
                    secondary = under_primary[0]
                    candidates = [primary[1]]
        elif between_caps:
            # No tiers <= $1.50, but tiers exist in ($1.50, $3.00]
            if len(between_caps) >= 2:
                primary = between_caps[-2]
                secondary = between_caps[-1]
                best = between_caps[-1]
                candidates = [p for _, p in reversed(between_caps)]
            else:
                primary = between_caps[0]
                best = between_caps[0]
                if above_secondary:
                    secondary = above_secondary[0]
                    candidates = [primary[1], secondary[1]]
                else:
                    secondary = between_caps[0]
                    candidates = [primary[1]]
        else:
            # All tiers exceed $3.00
            if len(above_secondary) >= 2:
                primary = above_secondary[0]
                secondary = above_secondary[1]
                best = above_secondary[1]
                candidates = [p for _, p in above_secondary]
            else:
                primary = above_secondary[0]
                secondary = above_secondary[0]
                best = above_secondary[0]
                candidates = [above_secondary[0][1]]

        return {
            'best': best,
            'primary': primary,
            'secondary': secondary,
            'candidates': candidates
        }

    def get_reliable_operator_products(
        self,
        country_id: int,
        platform_id: int,
        operator_id: int,
        max_price_usd: float = None
    ) -> dict:
        """Fetches product tiers for a specific carrier operator_id and picks its highest-priced
        (last) product tier by default (no $1.50 cap).
        """
        products = self.get_products(
            country_id=country_id,
            platform_id=platform_id,
            operator_id=operator_id,
            limit=200
        ) or []
        return self._pick_reliable_tiers_from_products(products, max_price_usd=max_price_usd)

    def get_reliable_country_operators(
        self,
        country_id: int,
        platform_id: int,
        max_operators: int = 5,
        max_price_usd: float = None
    ) -> list:
        """For countries/services that have named carrier operators on SMSCode (e.g. UK, Germany, Netherlands,
        Indonesia, France, Spain, etc.), fetches up to `max_operators` (5) carrier operators and selects
        the LAST product tier with the HIGHEST price for each operator (no $1.50 cap).
        """
        raw_ops = self.get_operators(country_id=country_id, platform_id=platform_id) or []
        if len(raw_ops) < 2:
            return []

        # Prioritize well-known major carriers first when a country has > 5 operators (e.g. UK has 10)
        PRIORITY_CARRIERS = {
            'vodafone': 1, 'o2': 2, 'ee': 3, 'three': 4, '3': 4, 'tmobile': 5, 't-mobile': 5,
            'telekom': 6, 'lebara': 7, 'lycamobile': 8, 'tesco': 9, 'giffgaff': 10,
            'orange': 11, 'sfr': 12, 'bouygues': 13, 'kpn': 14, 'movistar': 15,
            'telkomsel': 16, 'indosat': 17, 'axis': 18, 'smartfren': 19,
            'mtn': 20, 'airtel': 21, 'glo': 22, '9mobile': 23,
            'rogers': 24, 'bell': 25, 'telus': 26, 'claro': 27, 'vivo': 28, 'tim': 29,
            'ortel_mobile': 30, 'fonic': 31
        }

        def _op_rank(op):
            code = str(op.get('code') or '').strip().lower()
            name = str(op.get('name') or '').strip().lower()
            for k, r in PRIORITY_CARRIERS.items():
                if code == k or k in code or k in name:
                    return (0, r, name)
            return (1, 50, name)

        sorted_ops = sorted(raw_ops, key=_op_rank)
        # Inspect up to 8 candidate operators concurrently to pick up to 5 with valid in-stock tiers
        candidates_to_check = sorted_ops[:8]

        from concurrent.futures import ThreadPoolExecutor

        def _fetch_one_op(op):
            op_id = op.get('operator_id')
            if not op_id:
                return None
            tier_info = self.get_reliable_operator_products(
                country_id=country_id,
                platform_id=platform_id,
                operator_id=op_id,
                max_price_usd=max_price_usd
            )
            best = tier_info.get('best')
            if not best:
                return None
            amt, prod = best
            disp_name = self._format_operator_display_name(op.get('code'), op.get('name'))
            return {
                'operator_id': op_id,
                'operator_code': op.get('code') or f"op_{op_id}",
                'operator_name': disp_name,
                'base_cost_usd': amt,
                'available': int(prod.get('available') or prod.get('available_count') or 100),
                'catalog_product_id': prod.get('catalog_product_id'),
                'cheapest_product_id': prod.get('id'),
                'product_id': prod.get('id')
            }

        results = []
        with ThreadPoolExecutor(max_workers=6) as executor:
            for res in executor.map(_fetch_one_op, candidates_to_check):
                if res:
                    results.append(res)

        if len(results) < 2:
            return []

        # Deduplicate by display name while preserving carrier priority order, taking up to max_operators (5)
        seen_names = set()
        deduped = []
        for r in results:
            name_key = r['operator_name'].lower()
            if name_key in seen_names:
                continue
            seen_names.add(name_key)
            deduped.append(r)
            if len(deduped) >= max_operators:
                break

        # Sort final selected operators (up to 5) by price ascending
        deduped.sort(key=lambda r: r['base_cost_usd'])
        return deduped

    def get_reliable_any_products(
        self,
        country_id: int,
        platform_id: int,
        max_price_usd: float = 1.50,
        secondary_max_price_usd: float = 3.00
    ) -> dict:
        """Fetches 'any' operator product tiers for a (country_id, platform_id):
        - Primary: highest-priced reliable tier <= max_price_usd ($1.50 max).
        - Secondary: highest-priced reliable tier <= secondary_max_price_usd ($3.00 max).
        Returns:
            {
                'primary': (amt, product_dict) or None,
                'secondary': (amt, product_dict) or None,
                'candidates': [product_dict, ...]  # Ordered by priority for failover
            }
        """
        products = self.get_products(country_id=country_id, platform_id=platform_id, operator_id=None, limit=500) or []
        if not products:
            return {'primary': None, 'secondary': None, 'candidates': []}

        # Filter to 'any' operator tiers (operator_id is None on SMSCode for 'any' tiers)
        any_prods = [
            p for p in products
            if p.get('operator_id') is None or str(p.get('operator_code') or '').lower() in ('', 'any')
        ]
        pool = any_prods if any_prods else products
        res = self._pick_reliable_tiers_from_products(
            pool,
            max_price_usd=max_price_usd,
            secondary_max_price_usd=secondary_max_price_usd
        )
        cands = []
        for c in res.get('candidates', []):
            if all(c.get('id') != existing.get('id') for existing in cands):
                cands.append(c)
        return {
            'primary': res.get('primary'),
            'secondary': res.get('secondary'),
            'candidates': cands
        }

    def get_country_id(self, code_or_slug: str) -> int:
        c_str = str(code_or_slug or '').strip().upper()
        common = {'US': 188, 'USA': 188, 'GB': 17, 'UK': 17, 'NG': 20, 'IN': 23, 'ID': 7, 'DE': 44, 'FR': 43}
        if c_str in common:
            return common[c_str]
        # Check local catalog.json first (instant, zero network overhead, all 242 countries)
        try:
            raw_cat = SIMProviderService._load_raw_catalog()
            cat_countries = raw_cat.get('countries', []) if isinstance(raw_cat, dict) else (raw_cat if isinstance(raw_cat, list) else [])
            for c in cat_countries:
                if (
                    str(c.get('country_code') or '').upper() == c_str
                    or str(c.get('country_name') or '').lower() == c_str.lower()
                    or str(c.get('country_slug') or '').lower() == c_str.lower()
                ):
                    if c.get('country_id'):
                        return int(c['country_id'])
        except Exception:
            pass
        countries = self.get_countries()
        for c in countries:
            if (c.get('code') or '').upper() == c_str or (c.get('name') or '').lower() == c_str.lower():
                return c['id']
        return 188

    def get_platform_id(self, service_code: str) -> int:
        s_clean = str(service_code or '').strip().lower()
        if s_clean.isdigit():
            return int(s_clean)
        core_map = {
            'whatsapp': 1, 'wa': 1, 'wa_biz': 1, 'whatsapp business': 1,
            'telegram': 2, 'tg': 2,
            'google': 5, 'gmail': 5, 'youtube': 5, 'go': 5, 'google-youtube-gmail': 5,
            'instagram': 3, 'ig': 3, 'threads': 3, 'instagram-threads': 3,
            'twitter': 6, 'tw': 6, 'x': 6, 'twitter-x': 6,
            'facebook': 4, 'fb': 4, 'meta': 4,
            'openai': 20, 'chatgpt': 20, 'dr': 20, 'openai-chatgpt': 20,
            'tiktok': 7, 'tiktok-douyin': 7, 'douyin': 7, 'lf': 7,
            'discord': 8, 'ds': 8,
            'apple': 12, 'icloud': 12, 'wx': 12, 'apple-icloud': 12,
            'paypal': 10, 'netflix': 15, 'uber': 18, 'snapchat': 13,
            'tinder': 9, 'microsoft': 11, 'amazon': 14
        }
        if s_clean in core_map:
            return core_map[s_clean]
        # Check local catalog.json first (covers all 1,236 services without extra HTTP call)
        try:
            raw_cat = SIMProviderService._load_raw_catalog()
            cat_services = raw_cat.get('services', []) if isinstance(raw_cat, dict) else []
            if cat_services:
                for s in cat_services:
                    if (s.get('code') or '').lower() == s_clean or (s.get('name') or '').lower() == s_clean:
                        if s.get('platform_id'):
                            return int(s['platform_id'])
                clean_norm = s_clean.replace('-', '').replace(' ', '')
                for s in cat_services:
                    s_norm = (s.get('code') or '').lower().replace('-', '').replace(' ', '')
                    n_norm = (s.get('name') or '').lower().replace('-', '').replace(' ', '')
                    if s_norm == clean_norm or n_norm == clean_norm:
                        if s.get('platform_id'):
                            return int(s['platform_id'])
        except Exception:
            pass
        services = self.get_services()
        # 1. Exact match on code or name
        for s in services:
            if s.get('code', '').lower() == s_clean or s.get('name', '').lower() == s_clean:
                return s['id']
        # 2. Match without hyphens or spaces
        clean_norm = s_clean.replace('-', '').replace(' ', '')
        for s in services:
            s_norm = s.get('code', '').lower().replace('-', '').replace(' ', '')
            n_norm = s.get('name', '').lower().replace('-', '').replace(' ', '')
            if s_norm == clean_norm or n_norm == clean_norm:
                return s['id']
        # 3. Substring match
        for s in services:
            if s_clean in s.get('code', '').lower() or s_clean in s.get('name', '').lower():
                return s['id']
        return 1

    def create_order(
        self,
        catalog_product_id: int = None,
        product_id: int = None,
        operator_id: int = None,
        max_price: str = None,
        prefer_provider: str = None,
        policy: str = 'cheapest'
    ) -> dict:
        """Create a new number order using SMSCode v2 API."""
        if not self.is_configured:
            return {'success': False, 'message': 'API key not configured'}

        headers = self._headers()
        headers['Idempotency-Key'] = str(uuid.uuid4())

        payload = {'quantity': 1}
        if product_id is not None:
            payload['product_id'] = int(product_id)
        elif catalog_product_id is not None:
            payload['catalog_product_id'] = int(catalog_product_id)
            payload['policy'] = policy or 'cheapest'
            if operator_id is not None:
                payload['operator_id'] = int(operator_id)
            if max_price:
                payload['max_price'] = str(max_price)
            if prefer_provider:
                payload['prefer_provider'] = str(prefer_provider)
        else:
            return {'success': False, 'message': 'catalog_product_id or product_id is required'}

        try:
            url = f"{self.base_url}/orders/create"
            r = requests.post(url, headers=headers, json=payload, timeout=20)
            if r.status_code in (200, 201):
                res_data = r.json().get('data', {})
                orders = res_data.get('orders', [])
                if orders:
                    ord0 = orders[0]
                    phone = ord0.get('phone_number', '')
                    order_id = str(ord0.get('id', ''))
                    cost = float(ord0.get('amount', {}).get('amount') or 0.0)
                    expires = ord0.get('expires_at')
                    op_name = ord0.get('operator_name')
                    return {
                        'success': True,
                        'provider_order_id': order_id,
                        'phone_number': phone,
                        'operator': op_name or 'standard',
                        'operator_id': ord0.get('operator_id'),
                        'provider_cost': cost,
                        'expires_at': expires,
                        'raw': ord0
                    }
                return {'success': False, 'message': 'No number allocated in order response'}

            err_data = {}
            try:
                err_data = r.json()
            except Exception:
                pass

            # Extract human-readable error message from nested SMSCode response
            err_obj = err_data.get('error') or {}
            if isinstance(err_obj, dict):
                clean_msg = err_obj.get('message') or err_obj.get('code') or ''
                raw_msg = err_obj
            elif isinstance(err_obj, str):
                clean_msg = err_obj
                raw_msg = err_obj
            elif isinstance(err_data.get('message'), str):
                clean_msg = err_data.get('message')
                raw_msg = err_data
            else:
                clean_msg = r.text
                raw_msg = clean_msg

            err_lower = (str(clean_msg) + " " + str(raw_msg)).lower()
            if (
                'provider_unavailable' in err_lower
                or 'no numbers available' in err_lower
                or 'no available' in err_lower
                or 'provider_error' in err_lower
                or 'out of stock' in err_lower
                or 'stock' in err_lower
                or 'not found' in err_lower
                or r.status_code in (404, 422)
            ):
                msg = 'No numbers currently available on this operator route. Please try another operator (such as Any Operator, Verizon, or T-Mobile) or check back shortly.'
            elif 'insufficient_balance' in err_lower or 'balance' in err_lower or r.status_code == 402:
                msg = 'System inventory is temporarily replenishing provider balance. Please try again in a few moments.'
            else:
                msg = f"Allocation temporarily unavailable: {clean_msg or 'Please try another operator.'}"

            return {'success': False, 'message': msg, 'raw_error': raw_msg, 'status_code': r.status_code}
        except Exception as e:
            return {'success': False, 'message': f"Connection error: {e}"}

    def buy_activation(
        self,
        country_code: str = 'US',
        service_code: str = 'whatsapp',
        operator: str = None,
        operator_id: int = None,
        catalog_product_id: int = None,
        product_id: int = None,
        **kwargs
    ) -> dict:
        """Unified method for number allocation."""
        if not self.is_configured:
            return {'success': False, 'message': 'Provider client not configured'}

        cc_clean = (country_code or 'US').strip().upper()
        sc_clean = (service_code or 'whatsapp').strip().lower()

        # Dedicated handling for US WhatsApp T-Mobile (operator_id=125):
        # Use the 2nd cheapest T-Mobile product tier instead of the unreliable 1st cheapest tier.
        op_str = str(operator or '').strip().lower()
        if cc_clean in ('US', 'USA') and sc_clean in ('whatsapp', 'wa', 'wa_biz') and (
            operator_id in (None, 0, 125) or op_str in ('tmobile', 't-mobile', 'any', 'basic', '125')
        ):
            tmo_candidates = []
            try:
                tmo_prods = self.get_products(country_id=188, platform_id=1, operator_id=125, limit=15) or []
                tmo_prods.sort(key=lambda p: float(p.get('price', {}).get('amount', 999)))
                if len(tmo_prods) >= 2:
                    # 2nd cheapest first, then 3rd cheapest if needed (skip index 0 cheapest)
                    for tp in tmo_prods[1:3]:
                        if tp.get('id'):
                            tmo_candidates.append(int(tp['id']))
                elif len(tmo_prods) == 1 and tmo_prods[0].get('id'):
                    tmo_candidates.append(int(tmo_prods[0]['id']))
            except Exception:
                pass

            for fallback_pid in (1371409346, 1370457972):
                if fallback_pid not in tmo_candidates:
                    tmo_candidates.append(fallback_pid)

            last_err = None
            for pid_target in tmo_candidates:
                res = self.create_order(product_id=pid_target)
                if res.get('success'):
                    return res
                last_err = res

            return last_err or {'success': False, 'message': 'No numbers currently available on T-Mobile route. Please try AT&T or Verizon.'}

        cid = self.get_country_id(country_code)
        pid = self.get_platform_id(service_code)

        # For all Other Countries (non-US):
        # 1. Immediately attempt the exact product_id selected by the user on the buying page first
        #    (zero extra catalog HTTP calls when the chosen tier is in stock).
        # 2. If that exact tier is out of stock:
        #    - When a specific named carrier (operator_id) was chosen, fail over ONLY to tiers on that
        #      same carrier whose wholesale cost does not exceed the selected tier's price.
        #    - When an 'any' operator route was chosen, fail over ONLY to 'any' tiers whose wholesale
        #      cost does not exceed the selected route's price (so Primary never silently bills Secondary).
        if cc_clean not in ('US', 'USA'):
            tried_pids = set()
            last_err = None

            if product_id:
                try:
                    pid_int = int(product_id)
                    tried_pids.add(pid_int)
                    res = self.create_order(product_id=pid_int)
                    if res.get('success'):
                        return res
                    last_err = res
                except Exception:
                    pass

            has_named_op = (operator_id is not None and str(operator_id).isdigit() and int(operator_id) > 0)
            op_code_str = str(operator or '').strip().lower()

            if has_named_op:
                op_info = self.get_reliable_operator_products(
                    country_id=cid,
                    platform_id=pid,
                    operator_id=int(operator_id),
                    max_price_usd=None
                )
                # Determine price ceiling from the selected product_id (or operator's best tier)
                max_allowed_cost = None
                all_op_cands = op_info.get('candidates', [])
                if product_id:
                    for cp in all_op_cands:
                        if str(cp.get('id')) == str(product_id):
                            try:
                                max_allowed_cost = float(cp.get('price', {}).get('amount') or 0.0)
                            except Exception:
                                pass
                            break
                if not max_allowed_cost and op_info.get('best'):
                    max_allowed_cost = float(op_info['best'][0])

                for cand_prod in all_op_cands:
                    cpid = cand_prod.get('id')
                    if not cpid:
                        continue
                    try:
                        cpid_int = int(cpid)
                        cand_amt = float(cand_prod.get('price', {}).get('amount') or 0.0)
                    except Exception:
                        continue
                    if cpid_int in tried_pids:
                        continue
                    if max_allowed_cost and cand_amt > max_allowed_cost + 1e-4:
                        continue
                    tried_pids.add(cpid_int)
                    res = self.create_order(product_id=cpid_int)
                    if res.get('success'):
                        return res
                    last_err = res
                    if len(tried_pids) >= 4:
                        break

                return last_err or {'success': False, 'message': 'No numbers currently available on this carrier route. Please try another carrier option.'}

            # 'Any' operator routes (Primary <= $1.50 / Secondary <= $3.00):
            reliable_info = self.get_reliable_any_products(
                country_id=cid,
                platform_id=pid,
                max_price_usd=1.50,
                secondary_max_price_usd=3.00
            )
            max_allowed_cost = 3.00
            if op_code_str == 'any_primary' and reliable_info.get('primary'):
                max_allowed_cost = float(reliable_info['primary'][0])
            elif reliable_info.get('secondary'):
                max_allowed_cost = float(reliable_info['secondary'][0])

            for cand_prod in reliable_info.get('candidates', []):
                cpid = cand_prod.get('id')
                if not cpid:
                    continue
                try:
                    cpid_int = int(cpid)
                    cand_amt = float(cand_prod.get('price', {}).get('amount') or 0.0)
                except Exception:
                    continue
                if cpid_int in tried_pids:
                    continue
                if max_allowed_cost and cand_amt > max_allowed_cost + 1e-4:
                    continue
                tried_pids.add(cpid_int)
                res = self.create_order(product_id=cpid_int)
                if res.get('success'):
                    return res
                last_err = res
                if len(tried_pids) >= 4:
                    break

            return last_err or {'success': False, 'message': 'No numbers currently available for this service/country.'}

        # US non-WhatsApp fallback: if product_id or catalog_product_id not provided, find cheapest catalog_product_id
        if not product_id and not catalog_product_id:
            products = self.get_products(cid, pid, operator_id=operator_id, limit=10)
            if products:
                products.sort(key=lambda p: float(p.get('price', {}).get('amount', 999)))
                cheapest = products[0]
                catalog_product_id = cheapest.get('catalog_product_id')
                if operator_id is None and cheapest.get('operator_id'):
                    operator_id = cheapest.get('operator_id')
            else:
                return {'success': False, 'message': 'No numbers currently available for this service/country.'}

        return self.create_order(
            catalog_product_id=catalog_product_id,
            product_id=product_id,
            operator_id=operator_id,
            policy='cheapest'
        )

    def check_order(self, provider_order_id: str) -> dict:
        """Poll order status and SMS OTP code."""
        if not self.is_configured or not provider_order_id:
            return {'success': False, 'has_sms': False}
        try:
            url = f"{self.base_url}/orders/{provider_order_id}"
            r = requests.get(url, headers=self._headers(), timeout=10)
            if r.status_code == 200:
                data = r.json()
                order = data.get('data') or {}
                status = str(order.get('status', 'ACTIVE')).upper()
                otp_code = order.get('otp_code')
                otp_text = order.get('otp_message')
                if not otp_code and otp_text:
                    otp_code = self._extract_otp_code(otp_text)
                has_sms = bool(otp_code)
                return {
                    'success': True,
                    'status': status,
                    'has_sms': has_sms,
                    'sms_code': otp_code,
                    'full_sms': otp_text or (f"Your verification code is: {otp_code}" if otp_code else None),
                    'phone_number': order.get('phone_number'),
                    'provider_sms_id': str(order.get('id', provider_order_id))
                }
            return {'success': False, 'has_sms': False, 'message': r.text}
        except Exception as e:
            return {'success': False, 'has_sms': False, 'message': str(e)}

    def cancel_order(self, provider_order_id: str) -> dict:
        """Cancel an order before receiving SMS (triggers instant provider refund)."""
        if not self.is_configured or not provider_order_id:
            return {'success': False, 'message': 'Client not configured'}
        try:
            url = f"{self.base_url}/orders/cancel"
            r = requests.post(url, headers=self._headers(), json={'id': int(provider_order_id)}, timeout=10)
            if r.status_code in (200, 204):
                return {'success': True, 'data': r.json() if r.text else {}}
            return {'success': False, 'message': r.text}
        except Exception as e:
            return {'success': False, 'message': str(e)}

    def finish_order(self, provider_order_id: str) -> dict:
        """Finalize order after SMS has been received."""
        if not self.is_configured or not provider_order_id:
            return {'success': True}
        try:
            url = f"{self.base_url}/orders/finish"
            r = requests.post(url, headers=self._headers(), json={'id': int(provider_order_id)}, timeout=10)
            return {'success': r.status_code in (200, 204)}
        except Exception:
            return {'success': True}

    def ban_order(self, provider_order_id: str) -> dict:
        return self.cancel_order(provider_order_id)

    @staticmethod
    def _extract_otp_code(text: str) -> Optional[str]:
        if not text:
            return None
        text_clean = str(text).strip()
        m = re.search(r'(?:code|codice|código|pin|verification\s*code|is)[:\s]+([A-Za-z0-9\-]{4,10})', text_clean, re.I)
        if m:
            c = m.group(1).strip()
            if any(ch.isdigit() for ch in c):
                return c
        m = re.search(r'\b(\d{3}-\d{3})\b', text_clean)
        if m:
            return m.group(1).strip()
        m = re.search(r'\b(\d{4,8})\b', text_clean)
        if m:
            return m.group(1).strip()
        return None


# Backward compatibility aliases
VirtualSMSClient = SMSCodeClient
FiveSimClient = SMSCodeClient


class SIMProviderService:
    """High-level service interface for Tgsims virtual number purchasing and catalog."""

    # ISO Country Code -> Metadata mapping for all VirtualSMS.io supported countries
    COUNTRY_SLUGS = {
        'US': {'slug': 'usa', 'name': 'United States', 'flag': '🇺🇸', 'dial': '+1'},
        'AO': {'slug': 'angola', 'name': 'Angola', 'flag': '🇦🇴', 'dial': '+244'},
        'AR': {'slug': 'argentina', 'name': 'Argentina', 'flag': '🇦🇷', 'dial': '+54'},
        'AT': {'slug': 'austria', 'name': 'Austria', 'flag': '🇦🇹', 'dial': '+43'},
        'BD': {'slug': 'bangladesh', 'name': 'Bangladesh', 'flag': '🇧🇩', 'dial': '+880'},
        'BE': {'slug': 'belgium', 'name': 'Belgium', 'flag': '🇧🇪', 'dial': '+32'},
        'BA': {'slug': 'bosniaandherzegovina', 'name': 'Bosnia and Herzegovina', 'flag': '🇧🇦', 'dial': '+387'},
        'BR': {'slug': 'brazil', 'name': 'Brazil', 'flag': '🇧🇷', 'dial': '+55'},
        'BG': {'slug': 'bulgaria', 'name': 'Bulgaria', 'flag': '🇧🇬', 'dial': '+359'},
        'CM': {'slug': 'cameroon', 'name': 'Cameroon', 'flag': '🇨🇲', 'dial': '+237'},
        'CA': {'slug': 'canada', 'name': 'Canada', 'flag': '🇨🇦', 'dial': '+1'},
        'TD': {'slug': 'chad', 'name': 'Chad', 'flag': '🇹🇩', 'dial': '+235'},
        'CN': {'slug': 'china', 'name': 'China', 'flag': '🇨🇳', 'dial': '+86'},
        'CO': {'slug': 'colombia', 'name': 'Colombia', 'flag': '🇨🇴', 'dial': '+57'},
        'HR': {'slug': 'croatia', 'name': 'Croatia', 'flag': '🇭🇷', 'dial': '+385'},
        'CZ': {'slug': 'czechrepublic', 'name': 'Czech Republic', 'flag': '🇨🇿', 'dial': '+420'},
        'EG': {'slug': 'egypt', 'name': 'Egypt', 'flag': '🇪🇬', 'dial': '+20'},
        'EE': {'slug': 'estonia', 'name': 'Estonia', 'flag': '🇪🇪', 'dial': '+372'},
        'FR': {'slug': 'france', 'name': 'France', 'flag': '🇫🇷', 'dial': '+33'},
        'GE': {'slug': 'georgia', 'name': 'Georgia', 'flag': '🇬🇪', 'dial': '+995'},
        'DE': {'slug': 'germany', 'name': 'Germany', 'flag': '🇩🇪', 'dial': '+49'},
        'GR': {'slug': 'greece', 'name': 'Greece', 'flag': '🇬🇷', 'dial': '+30'},
        'HK': {'slug': 'hongkong', 'name': 'Hong Kong', 'flag': '🇭🇰', 'dial': '+852'},
        'HU': {'slug': 'hungary', 'name': 'Hungary', 'flag': '🇭🇺', 'dial': '+36'},
        'IN': {'slug': 'india', 'name': 'India', 'flag': '🇮🇳', 'dial': '+91'},
        'ID': {'slug': 'indonesia', 'name': 'Indonesia', 'flag': '🇮🇩', 'dial': '+62'},
        'IQ': {'slug': 'iraq', 'name': 'Iraq', 'flag': '🇮🇶', 'dial': '+964'},
        'IE': {'slug': 'ireland', 'name': 'Ireland', 'flag': '🇮🇪', 'dial': '+353'},
        'IL': {'slug': 'israel', 'name': 'Israel', 'flag': '🇮🇱', 'dial': '+972'},
        'IT': {'slug': 'italy', 'name': 'Italy', 'flag': '🇮🇹', 'dial': '+39'},
        'KZ': {'slug': 'kazakhstan', 'name': 'Kazakhstan', 'flag': '🇰🇿', 'dial': '+7'},
        'KE': {'slug': 'kenya', 'name': 'Kenya', 'flag': '🇰🇪', 'dial': '+254'},
        'KG': {'slug': 'kyrgyzstan', 'name': 'Kyrgyzstan', 'flag': '🇰🇬', 'dial': '+996'},
        'LV': {'slug': 'latvia', 'name': 'Latvia', 'flag': '🇱🇻', 'dial': '+371'},
        'LR': {'slug': 'liberia', 'name': 'Liberia', 'flag': '🇱🇷', 'dial': '+231'},
        'LT': {'slug': 'lithuania', 'name': 'Lithuania', 'flag': '🇱🇹', 'dial': '+370'},
        'MY': {'slug': 'malaysia', 'name': 'Malaysia', 'flag': '🇲🇾', 'dial': '+60'},
        'MX': {'slug': 'mexico', 'name': 'Mexico', 'flag': '🇲🇽', 'dial': '+52'},
        'MD': {'slug': 'moldova', 'name': 'Moldova', 'flag': '🇲🇩', 'dial': '+373'},
        'MA': {'slug': 'morocco', 'name': 'Morocco', 'flag': '🇲🇦', 'dial': '+212'},
        'NL': {'slug': 'netherlands', 'name': 'Netherlands', 'flag': '🇳🇱', 'dial': '+31'},
        'NZ': {'slug': 'newzealand', 'name': 'New Zealand', 'flag': '🇳🇿', 'dial': '+64'},
        'NG': {'slug': 'nigeria', 'name': 'Nigeria', 'flag': '🇳🇬', 'dial': '+234'},
        'PE': {'slug': 'peru', 'name': 'Peru', 'flag': '🇵🇪', 'dial': '+51'},
        'PH': {'slug': 'philippines', 'name': 'Philippines', 'flag': '🇵🇭', 'dial': '+63'},
        'PL': {'slug': 'poland', 'name': 'Poland', 'flag': '🇵🇱', 'dial': '+48'},
        'PT': {'slug': 'portugal', 'name': 'Portugal', 'flag': '🇵🇹', 'dial': '+351'},
        'RO': {'slug': 'romania', 'name': 'Romania', 'flag': '🇷🇴', 'dial': '+40'},
        'SK': {'slug': 'slovakia', 'name': 'Slovakia', 'flag': '🇸🇰', 'dial': '+421'},
        'SI': {'slug': 'slovenia', 'name': 'Slovenia', 'flag': '🇸🇮', 'dial': '+386'},
        'ZA': {'slug': 'southafrica', 'name': 'South Africa', 'flag': '🇿🇦', 'dial': '+27'},
        'ES': {'slug': 'spain', 'name': 'Spain', 'flag': '🇪🇸', 'dial': '+34'},
        'SE': {'slug': 'sweden', 'name': 'Sweden', 'flag': '🇸🇪', 'dial': '+46'},
        'TH': {'slug': 'thailand', 'name': 'Thailand', 'flag': '🇹🇭', 'dial': '+66'},
        'TR': {'slug': 'turkey', 'name': 'Turkey', 'flag': '🇹🇷', 'dial': '+90'},
        'UA': {'slug': 'ukraine', 'name': 'Ukraine', 'flag': '🇺🇦', 'dial': '+380'},
        'GB': {'slug': 'unitedkingdom', 'name': 'United Kingdom', 'flag': '🇬🇧', 'dial': '+44'},
        'UZ': {'slug': 'uzbekistan', 'name': 'Uzbekistan', 'flag': '🇺🇿', 'dial': '+998'},
        'VN': {'slug': 'vietnam', 'name': 'Vietnam', 'flag': '🇻🇳', 'dial': '+84'},
    }

    # Common service display name -> VirtualSMS service code mapping
    SERVICE_SLUGS = {
        'wa': {'code': 'wa', 'name': 'WhatsApp'},
        'whatsapp': {'code': 'wa', 'name': 'WhatsApp'},
        'wa_biz': {'code': 'wa_biz', 'name': 'WhatsApp Business'},
        'whatsapp business': {'code': 'wa_biz', 'name': 'WhatsApp Business'},
        'tg': {'code': 'tg', 'name': 'Telegram'},
        'telegram': {'code': 'tg', 'name': 'Telegram'},
        'go': {'code': 'go', 'name': 'Google / Gmail / YouTube'},
        'google': {'code': 'go', 'name': 'Google / Gmail / YouTube'},
        'gmail': {'code': 'go', 'name': 'Google / Gmail / YouTube'},
        'youtube': {'code': 'go', 'name': 'Google / Gmail / YouTube'},
        'dr': {'code': 'dr', 'name': 'OpenAI / ChatGPT'},
        'openai': {'code': 'dr', 'name': 'OpenAI / ChatGPT'},
        'chatgpt': {'code': 'dr', 'name': 'OpenAI / ChatGPT'},
        'ig': {'code': 'ig', 'name': 'Instagram / Threads'},
        'instagram': {'code': 'ig', 'name': 'Instagram / Threads'},
        'threads': {'code': 'ig', 'name': 'Instagram / Threads'},
        'lf': {'code': 'lf', 'name': 'TikTok'},
        'tiktok': {'code': 'lf', 'name': 'TikTok'},
        'douyin': {'code': 'lf', 'name': 'TikTok'},
        'fb': {'code': 'fb', 'name': 'Facebook / Meta'},
        'facebook': {'code': 'fb', 'name': 'Facebook / Meta'},
        'meta': {'code': 'fb', 'name': 'Facebook / Meta'},
        'tw': {'code': 'tw', 'name': 'Twitter / X'},
        'twitter': {'code': 'tw', 'name': 'Twitter / X'},
        'x': {'code': 'tw', 'name': 'Twitter / X'},
        'oi': {'code': 'oi', 'name': 'Tinder'},
        'tinder': {'code': 'oi', 'name': 'Tinder'},
        'ds': {'code': 'ds', 'name': 'Discord'},
        'discord': {'code': 'ds', 'name': 'Discord'},
        'fu': {'code': 'fu', 'name': 'Snapchat'},
        'snapchat': {'code': 'fu', 'name': 'Snapchat'},
        'nf': {'code': 'nf', 'name': 'Netflix'},
        'netflix': {'code': 'nf', 'name': 'Netflix'},
        'ub': {'code': 'ub', 'name': 'Uber'},
        'uber': {'code': 'ub', 'name': 'Uber'},
        'wx': {'code': 'wx', 'name': 'Apple ID / iCloud'},
        'apple': {'code': 'wx', 'name': 'Apple ID / iCloud'},
        'icloud': {'code': 'wx', 'name': 'Apple ID / iCloud'},
        'mm': {'code': 'mm', 'name': 'Microsoft'},
        'microsoft': {'code': 'mm', 'name': 'Microsoft'},
        'am': {'code': 'am', 'name': 'Amazon'},
        'amazon': {'code': 'am', 'name': 'Amazon'},
        'ts': {'code': 'ts', 'name': 'PayPal'},
        'paypal': {'code': 'ts', 'name': 'PayPal'},
        'mb': {'code': 'mb', 'name': 'Yahoo'},
        'yahoo': {'code': 'mb', 'name': 'Yahoo'},
        'mt': {'code': 'mt', 'name': 'Steam'},
        'steam': {'code': 'mt', 'name': 'Steam'},
        'li': {'code': 'li', 'name': 'LinkedIn'},
        'linkedin': {'code': 'li', 'name': 'LinkedIn'},
        'bl': {'code': 'bl', 'name': 'Bigo Live'},
        'bigo live': {'code': 'bl', 'name': 'Bigo Live'},
        're': {'code': 're', 'name': 'Reddit'},
        'reddit': {'code': 're', 'name': 'Reddit'},
        'bank verification': {'code': 'ot', 'name': 'Bank Verification'},
        'bank': {'code': 'ot', 'name': 'Bank Verification'},
        'other': {'code': 'ot', 'name': 'Other Platforms'},
        'ot': {'code': 'ot', 'name': 'Other Platforms'}
    }

    _client = None
    _tv_client = None

    @classmethod
    def get_textverified_client(cls):
        if cls._tv_client is not None:
            return cls._tv_client
        import os
        try:
            from textverified import TextVerified
        except ImportError:
            return None
        
        api_key = (os.getenv('TEXTVERIFIED_API_KEY') or getattr(Config, 'TEXTVERIFIED_API_KEY', '')).strip()
        api_username = (os.getenv('TEXTVERIFIED_USERNAME') or getattr(Config, 'TEXTVERIFIED_USERNAME', '')).strip()
        if not api_key or not api_username:
            return None
        try:
            cls._tv_client = TextVerified(api_key=api_key, api_username=api_username)
            return cls._tv_client
        except Exception as e:
            print(f"[SIMProviderService] Error initializing TextVerified: {e}")
            return None

    @classmethod
    def get_smscode_client(cls) -> SMSCodeClient:
        if cls._client is None:
            cls._client = SMSCodeClient()
        return cls._client

    @classmethod
    def get_virtualsms_client(cls) -> SMSCodeClient:
        return cls.get_smscode_client()

    @classmethod
    def get_client(cls) -> SMSCodeClient:
        return cls.get_smscode_client()

    @staticmethod
    def _get_service_code_aliases(sc: str) -> list:
        """Returns normalized candidate service codes (including standard & catalog aliases)."""
        sc_clean = (sc or '').strip().lower()
        if not sc_clean:
            return []
        alias_groups = [
            ('whatsapp', 'wa', 'wa_biz'),
            ('telegram', 'tg'),
            ('google', 'google-youtube-gmail', 'gmail', 'youtube', 'go'),
            ('instagram', 'instagram-threads', 'threads', 'ig'),
            ('tiktok', 'tiktok-douyin', 'douyin', 'lf'),
            ('twitter', 'twitter-x', 'x', 'tw'),
            ('facebook', 'meta', 'fb'),
            ('openai', 'openai-chatgpt', 'chatgpt', 'dr'),
            ('apple', 'apple-icloud', 'icloud', 'wx'),
            ('discord', 'ds'),
            ('snapchat', 'fu'),
            ('netflix', 'nf'),
            ('uber', 'ub'),
            ('tinder', 'oi'),
            ('microsoft', 'mm'),
            ('amazon', 'am'),
            ('paypal', 'ts'),
        ]
        cands = [sc_clean]
        for grp in alias_groups:
            if sc_clean in grp:
                for item in grp:
                    if item not in cands:
                        cands.append(item)
                break
        return cands

    @classmethod
    def calculate_retail_price(
        cls,
        base_cost: float,
        service_code: str = None,
        provider_type: str = 'smscode',
        country_code: str = 'US',
        route_type: str = None
    ) -> tuple[float, float]:
        """Calculates retail price and profit margin in USD using admin-configured markup and overrides.
        Supports:
        - TextVerified US service overrides (provider_type == 'textverified')
        - SMSCode Country + Service (+ optional Primary/Secondary route) overrides across all countries,
          as well as global ('all:<service>') and US ('us:<service>' or '<service>') overrides.
        """
        if base_cost <= 0:
            base_cost = 0.50

        try:
            from app.services.settings_service import SettingsService
            if provider_type == 'textverified':
                pct, floor = SettingsService.get_textverified_markup()
            else:
                pct, floor = SettingsService.get_smscode_markup()

            if service_code:
                sc_candidates = cls._get_service_code_aliases(service_code)
                all_overrides = SettingsService.get_price_overrides()
                if provider_type == 'textverified':
                    allowed_provs = ('textverified', 'all')
                else:
                    allowed_provs = ('smscode', '5sim', 'virtualsms', 'all')

                overrides = {
                    o['service_code'].strip().lower(): float(o['override_price_usd'])
                    for o in all_overrides
                    if o.get('provider_type') in allowed_provs and o.get('is_active', True) and o.get('service_code')
                }

                if provider_type == 'textverified':
                    for cand in sc_candidates:
                        if cand in overrides:
                            override_p = overrides[cand]
                            return override_p, round(override_p - base_cost, 4)
                else:
                    cc = (country_code or 'US').strip().lower()
                    if cc == 'usa':
                        cc = 'us'
                    elif cc == 'uk':
                        cc = 'gb'

                    rt_raw = (route_type or '').strip().lower()
                    if 'primary' in rt_raw or rt_raw == 'route_1':
                        rt = 'primary'
                    elif 'secondary' in rt_raw or rt_raw == 'route_2':
                        rt = 'secondary'
                    else:
                        rt = ''

                    lookup_keys = []
                    # 1. Exact Country + Service + Route (e.g. 'gb:whatsapp:primary')
                    if rt:
                        for cand in sc_candidates:
                            lookup_keys.append(f"{cc}:{cand}:{rt}")
                    # 2. Exact Country + Service (All Routes, e.g. 'gb:whatsapp')
                    for cand in sc_candidates:
                        lookup_keys.append(f"{cc}:{cand}")
                    # 3. Exact Country + ALL Services + Route (e.g. 'gb:all:primary')
                    if rt:
                        lookup_keys.append(f"{cc}:all:{rt}")
                    # 4. Exact Country + ALL Services (All Routes, e.g. 'gb:all')
                    lookup_keys.append(f"{cc}:all")
                    # 5. Legacy US-only service key without country prefix (only when country is US)
                    if cc == 'us':
                        for cand in sc_candidates:
                            lookup_keys.append(cand)
                    # 6. Global All-Countries + Service + Route (e.g. 'all:whatsapp:primary')
                    if rt:
                        for cand in sc_candidates:
                            lookup_keys.append(f"all:{cand}:{rt}")
                    # 7. Global All-Countries + Service (e.g. 'all:whatsapp')
                    for cand in sc_candidates:
                        lookup_keys.append(f"all:{cand}")
                    # 8. Global All-Countries + ALL Services (+ Route)
                    if rt:
                        lookup_keys.append(f"all:all:{rt}")
                    lookup_keys.append("all:all")

                    for k in lookup_keys:
                        if k in overrides:
                            override_p = overrides[k]
                            return override_p, round(override_p - base_cost, 4)
        except Exception:
            pct, floor = 0.0, 0.0

        if pct <= 0.0 and floor <= 0.0:
            retail_price = round(base_cost, 2)
            profit_margin = 0.0
        else:
            profit = max(base_cost * (pct / 100.0), floor)
            retail_price = round(base_cost + profit, 2)
            profit_margin = round(retail_price - base_cost, 4)
        return retail_price, profit_margin

    _cached_raw_catalog = None
    _cached_whatsapp_operators = None
    _cached_telegram_operators = None

    @classmethod
    def get_whatsapp_operator_info(cls, country_slug: str) -> dict:
        """Retrieves the 2nd cheapest clean operator route for WhatsApp in a given country to bypass recycled numbers."""
        if cls._cached_whatsapp_operators is None:
            import json
            data_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data', 'whatsapp_operators.json')
            if os.path.exists(data_path):
                try:
                    with open(data_path, 'r', encoding='utf-8') as f:
                        cls._cached_whatsapp_operators = json.load(f)
                except Exception as e:
                    print(f"[SIMProviderService] Error loading whatsapp_operators.json: {e}")
                    cls._cached_whatsapp_operators = {}
            else:
                cls._cached_whatsapp_operators = {}

        c_clean = (country_slug or '').lower().replace(' ', '').replace('_', '')
        alias_map = {
            'uk': 'england',
            'unitedkingdom': 'england',
            'greatbritain': 'england',
            'gb': 'england',
            'us': 'usa',
            'unitedstates': 'usa'
        }
        lookup_key = alias_map.get(c_clean, c_clean)
        return cls._cached_whatsapp_operators.get(lookup_key) or {}

    @classmethod
    def get_telegram_operator_info(cls, country_slug: str) -> dict:
        """Retrieves the 2nd cheapest clean operator route for Telegram in a given country to bypass recycled numbers."""
        if cls._cached_telegram_operators is None:
            import json
            data_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data', 'telegram_operators.json')
            if os.path.exists(data_path):
                try:
                    with open(data_path, 'r', encoding='utf-8') as f:
                        cls._cached_telegram_operators = json.load(f)
                except Exception as e:
                    print(f"[SIMProviderService] Error loading telegram_operators.json: {e}")
                    cls._cached_telegram_operators = {}
            else:
                cls._cached_telegram_operators = {}

        c_clean = (country_slug or '').lower().replace(' ', '').replace('_', '')
        alias_map = {
            'uk': 'england',
            'unitedkingdom': 'england',
            'greatbritain': 'england',
            'gb': 'england',
            'us': 'usa',
            'unitedstates': 'usa'
        }
        lookup_key = alias_map.get(c_clean, c_clean)
        return cls._cached_telegram_operators.get(lookup_key) or {}

    @classmethod
    def _load_raw_catalog(cls):
        if cls._cached_raw_catalog is not None:
            return cls._cached_raw_catalog

        import json
        json_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data', 'catalog.json')
        if os.path.exists(json_path):
            try:
                with open(json_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        # Filter out US from countries list (handled separately in US page)
                        raw_countries = data.get('countries', [])
                        filtered_countries = [c for c in raw_countries if c.get('country_code', '').upper() != 'US']
                        data['countries'] = filtered_countries
                        cls._cached_raw_catalog = data
                        return data
                    elif isinstance(data, list) and len(data) > 0:
                        filtered_data = [c for c in data if c.get('country_code', '').upper() != 'US']
                        cls._cached_raw_catalog = filtered_data
                        return filtered_data
            except Exception as e:
                print(f"[SIMProviderService] Error reading catalog.json: {e}")
        return []

    _cached_dynamic_catalog = None
    _cached_dynamic_catalog_key = None

    @classmethod
    def get_catalog(cls):
        """Returns country and service catalog loaded from app/data/catalog.json.
        Covers all 242 countries and all 1,236 SMSCode services with dynamic markups applied.
        Overrides apply strictly to US numbers and are not polluted into global other-country catalog lines.
        """
        try:
            from app.services.settings_service import SettingsService
            pct, floor = SettingsService.get_smscode_markup()
        except Exception:
            pct, floor = 25.0, 0.25

        current_key = (pct, floor)
        if cls._cached_dynamic_catalog is not None and cls._cached_dynamic_catalog_key == current_key:
            return cls._cached_dynamic_catalog

        raw_data = cls._load_raw_catalog()
        if not raw_data:
            return {
                'countries': [
                    {
                        'country_code': 'GB',
                        'country_name': 'United Kingdom',
                        'country_slug': 'england',
                        'flag': '🇬🇧',
                        'dial': '+44',
                    }
                ],
                'services': [
                    {'name': 'WhatsApp', 'code': 'whatsapp', 'platform_id': 1, 'is_core': True, 'base_cost': 0.50, 'price': 0.50, 'available': 1000},
                    {'name': 'Telegram', 'code': 'telegram', 'platform_id': 2, 'is_core': True, 'base_cost': 0.30, 'price': 0.30, 'available': 1000},
                    {'name': 'Google / Gmail', 'code': 'google', 'platform_id': 5, 'is_core': True, 'base_cost': 0.20, 'price': 0.20, 'available': 1000}
                ]
            }

        if isinstance(raw_data, dict):
            countries = raw_data.get('countries', [])
            raw_services = raw_data.get('services', [])
            processed_services = []
            for s in raw_services:
                s_copy = dict(s)
                base = float(s.get('base_cost') or s.get('base_price') or s.get('price', 0.20))
                s_copy['base_cost'] = base

                if pct <= 0.0 and floor <= 0.0:
                    s_copy['price'] = round(base, 2)
                else:
                    profit = max(base * (pct / 100.0), floor)
                    s_copy['price'] = round(base + profit, 2)
                processed_services.append(s_copy)

            res = {'countries': countries, 'services': processed_services}
            cls._cached_dynamic_catalog = res
            cls._cached_dynamic_catalog_key = current_key
            return res

        # Legacy list of country dicts
        dynamic_catalog = []
        for c in raw_data:
            c_copy = dict(c)
            services_list = []
            for s in c.get('services', []):
                s_copy = dict(s)
                base = float(s.get('base_cost') or s.get('base_price') or s.get('price', 0.20))
                s_copy['base_cost'] = base

                if pct <= 0.0 and floor <= 0.0:
                    s_copy['price'] = round(base, 2)
                else:
                    profit = max(base * (pct / 100.0), floor)
                    s_copy['price'] = round(base + profit, 2)
                services_list.append(s_copy)
            c_copy['services'] = services_list
            dynamic_catalog.append(c_copy)
        cls._cached_dynamic_catalog = dynamic_catalog
        cls._cached_dynamic_catalog_key = current_key
        return dynamic_catalog

    @classmethod
    def purchase_number(
        cls,
        country_code: str,
        service_name: str,
        operator: str = 'any',
        service_code: str = None,
        operator_id: int = None,
        catalog_product_id: int = None,
        product_id: int = None
    ) -> dict:
        """Allocates a virtual number using SMSCode.gg API.
        Falls back to local preview mode if API key is not configured.
        """
        client = cls.get_client()
        cc_clean = (country_code or 'US').upper().strip()
        svc_clean = (service_name or 'WhatsApp').strip()

        # Map country to metadata and slug
        c_meta = cls.COUNTRY_SLUGS.get(cc_clean)
        if c_meta:
            country_slug = c_meta['slug']
            country_name = c_meta['name']
        else:
            cat = cls.get_catalog()
            country_list = cat.get('countries', []) if isinstance(cat, dict) else cat
            matched = next((c for c in country_list if c.get('country_code', '').upper() == cc_clean or c.get('country_slug', '').lower() == cc_clean.lower()), None)
            if matched:
                country_slug = matched.get('country_slug', cc_clean.lower())
                country_name = matched.get('country_name', cc_clean)
            else:
                country_slug = cc_clean.lower()
                country_name = cc_clean

        # Resolve service code
        if service_code:
            svc_code_clean = str(service_code).strip().lower()
        else:
            svc_lookup = svc_clean.lower().split('/')[0].strip()
            s_meta = cls.SERVICE_SLUGS.get(svc_lookup)
            if s_meta:
                svc_code_clean = s_meta['code']
            else:
                svc_code_clean = svc_lookup.replace(' ', '').replace('-', '').lower()

        # Handle numeric operator string passed as operator
        if operator_id is None and operator and str(operator).isdigit():
            try:
                operator_id = int(operator)
            except Exception:
                pass

        order_ref = f"TGS-SIM-{uuid.uuid4().hex[:6].upper()}"

        # If SMSCode client is configured, make live API purchase
        if client.is_configured:
            buy_res = client.buy_activation(
                country_code=cc_clean,
                service_code=svc_code_clean,
                operator_id=operator_id,
                operator=operator,
                catalog_product_id=catalog_product_id,
                product_id=product_id
            )
            if not buy_res.get('success'):
                return buy_res

            prov_id = buy_res.get('provider_order_id')
            phone = buy_res.get('phone_number')
            prov_cost = float(buy_res.get('provider_cost') or 0.0)
            allocated_op = buy_res.get('operator') or (str(operator) if operator and operator != 'any' else 'standard')
            retail_price, margin = cls.calculate_retail_price(
                base_cost=prov_cost,
                service_code=svc_code_clean,
                provider_type='smscode',
                country_code=cc_clean,
                route_type=operator
            )

            return {
                'success': True,
                'order_reference': order_ref,
                'phone_number': phone,
                'provider_order_id': prov_id,
                'country_code': cc_clean,
                'country_name': country_name,
                'country_slug': country_slug,
                'service_name': svc_clean,
                'service_code': svc_code_clean,
                'operator': allocated_op,
                'provider_cost': prov_cost,
                'retail_price': retail_price,
                'profit_margin': margin,
                'expires_at': buy_res.get('expires_at'),
                'is_esim': False,
                'status': 'pending'
            }

        # Fallback simulation for sandbox / preview before live funding
        prefix = c_meta.get('dial', '+1') if c_meta else '+1'
        import random
        random_digits = f"{random.randint(100, 999)} {random.randint(1000, 9999)}"
        phone_number = f"{prefix} 555-{random_digits}"
        prov_id = f"SIM-{uuid.uuid4().hex[:8].upper()}"

        return {
            'success': True,
            'order_reference': order_ref,
            'phone_number': phone_number,
            'provider_order_id': prov_id,
            'country_code': cc_clean,
            'country_name': c_meta['name'] if c_meta else country_name,
            'country_slug': country_slug,
            'service_name': svc_clean,
            'service_code': svc_code_clean,
            'operator': 'standard',
            'provider_cost': 0.50,
            'retail_price': 1.00,
            'profit_margin': 0.50,
            'is_esim': False,
            'status': 'pending'
        }

    @classmethod
    def _extract_code_from_text(cls, text: str) -> str:
        """Extracts OTP/verification code from raw SMS text using pattern matching."""
        if not text:
            return None
        import re
        # Pattern 1: Look for explicit labels: "code: 123456", "otp is 123456", "code 546-514"
        m = re.search(r'(?:code|otp|c[oó]digo|pin|passcode|verification|verify)\s*(?:is|:|=|-)?\s*([A-Za-z0-9\-]{4,8})\b', text, re.IGNORECASE)
        if m:
            c = m.group(1).strip()
            if any(ch.isdigit() for ch in c):
                return c

        # Pattern 2: Split format like "546-514" or "123-456"
        m_split = re.search(r'\b(\d{3})[- ](\d{3})\b', text)
        if m_split:
            return f"{m_split.group(1)}-{m_split.group(2)}"

        # Pattern 3: Standalone 4 to 8 digit numbers
        matches = re.findall(r'\b\d{4,8}\b', text)
        if matches:
            sixes = [x for x in matches if len(x) == 6]
            if sixes:
                return sixes[0]
            fives = [x for x in matches if len(x) == 5]
            if fives:
                return fives[0]
            fours = [x for x in matches if len(x) == 4]
            if fours:
                return fours[0]
            return matches[0]

        return None

    @classmethod
    def check_sms(cls, order_id: str) -> dict:
        """Polls 5sim or TextVerified for incoming SMS."""
        client = cls.get_client()

        # Find order in DB to get provider_order_id and created_at
        from app.services.supabase_client import get_supabase_admin, reset_supabase_admin
        admin = get_supabase_admin()
        prov_order_id = None
        order = None
        if admin:
            for attempt in range(2):
                try:
                    import uuid
                    is_valid_uuid = False
                    try:
                        uuid.UUID(str(order_id))
                        is_valid_uuid = True
                    except (ValueError, TypeError):
                        is_valid_uuid = False

                    if is_valid_uuid:
                        q = admin.table('sim_orders').select('*').or_(f"id.eq.{order_id},order_reference.eq.{order_id}")
                    else:
                        q = admin.table('sim_orders').select('*').eq('order_reference', order_id)
                    res = q.limit(1).execute()
                    if res.data and len(res.data) > 0:
                        order = res.data[0]
                        prov_order_id = order.get('provider_order_id')
                    break
                except Exception as e:
                    err_str = str(e).lower()
                    if ('10054' in err_str or 'connection' in err_str or 'closed' in err_str) and attempt == 0:
                        reset_supabase_admin()
                        admin = get_supabase_admin(fresh=True)
                        continue
                    print(f"[check_sms] error looking up order: {e}")
                    break

        if not prov_order_id:
            for o in mock_db.sim_orders:
                if o.get('id') == order_id or o.get('order_reference') == order_id:
                    order = o
                    prov_order_id = o.get('provider_order_id')
                    break

        if prov_order_id and prov_order_id.startswith('TXTV-'):
            tv_id = prov_order_id[5:]
            if tv_id.startswith('DEMO-'):
                return {
                    'has_sms': False,
                    'sms_code': None,
                    'full_sms': None,
                    'status': 'PENDING'
                }
            tv_client = cls.get_textverified_client()
            if tv_client:
                try:
                    import datetime
                    import dateutil.parser
                    verification = tv_client.verifications.details(tv_id)

                    # If this verification was previously reactivated, TextVerified spawned a newer verification
                    if 'reactivated' in str(getattr(verification, 'state', '')).lower():
                        clean_num = ''.join(ch for ch in str(verification.number) if ch.isdigit())
                        clean_num_10 = clean_num[1:] if len(clean_num) == 11 and clean_num.startswith('1') else clean_num
                        try:
                            v_list = list(tv_client.verifications.list())
                            for v in v_list[:10]:
                                v_clean = ''.join(ch for ch in str(getattr(v, 'number', '')) if ch.isdigit())
                                v_st = str(getattr(v, 'state', '')).lower()
                                if (v_clean == clean_num or v_clean == clean_num_10) and v.id != tv_id and any(s in v_st for s in ['pending', 'active', 'open', 'completed']):
                                    tv_id = v.id
                                    verification = tv_client.verifications.details(tv_id)
                                    if admin and order:
                                        try:
                                            admin.table('sim_orders').update({'provider_order_id': f"TXTV-{tv_id}"}).eq('id', order['id']).execute()
                                        except Exception:
                                            pass
                                    break
                        except Exception as ex_spawn:
                            print(f"[check_sms] error checking spawned verification: {ex_spawn}")

                    sms_list = tv_client.sms.list(data=verification)
                    items = list(sms_list)
                    if items:
                        # Sort newest SMS first
                        items.sort(
                            key=lambda s: getattr(s, 'created_at', None) or datetime.datetime.min.replace(tzinfo=datetime.timezone.utc),
                            reverse=True
                        )

                        # Filter out SMS messages that are older than this verification's activation window
                        v_created = getattr(verification, 'created_at', None)
                        valid_sms = None
                        for cand in items:
                            if v_created and hasattr(cand, 'created_at') and cand.created_at:
                                c_dt = cand.created_at
                                if c_dt.tzinfo is None:
                                    c_dt = c_dt.replace(tzinfo=datetime.timezone.utc)
                                vc_dt = v_created
                                if vc_dt.tzinfo is None:
                                    vc_dt = vc_dt.replace(tzinfo=datetime.timezone.utc)
                                # Allow 15s leniency for network/server clock skew
                                if (c_dt - vc_dt).total_seconds() >= -15:
                                    valid_sms = cand
                                    break
                            else:
                                valid_sms = cand
                                break

                        if valid_sms:
                            raw_code = getattr(valid_sms, 'parsed_code', None)
                            raw_text = getattr(valid_sms, 'sms_content', None) or ""
                            code = raw_code or cls._extract_code_from_text(raw_text)
                            if not code and raw_text:
                                code = raw_text.strip()
                            sms_id = getattr(valid_sms, 'id', str(len(items)))
                            return {
                                'has_sms': True,
                                'sms_code': code,
                                'full_sms': raw_text or (f"Your verification code is: {code}" if code else "Verification code received."),
                                'provider_sms_id': sms_id
                            }
                        else:
                            st = verification.state.value if hasattr(verification.state, 'value') else str(verification.state)
                            return {
                                'has_sms': False,
                                'sms_code': None,
                                'full_sms': None,
                                'status': st
                            }
                    else:
                        st = verification.state.value if hasattr(verification.state, 'value') else str(verification.state)
                        return {
                            'has_sms': False,
                            'sms_code': None,
                            'full_sms': None,
                            'status': st
                        }
                except Exception as e:
                    print(f"[SIMProviderService] TextVerified check_sms error: {e}")

        if client.is_configured and prov_order_id and not prov_order_id.startswith('SIM-') and not prov_order_id.startswith('USCA-'):
            check_res = client.check_order(prov_order_id)
            if check_res.get('has_sms'):
                return check_res
            return {
                'has_sms': False,
                'sms_code': None,
                'full_sms': None,
                'status': check_res.get('status', 'PENDING')
            }

        return {
            'has_sms': False,
            'sms_code': None,
            'full_sms': None,
            'status': 'PENDING'
        }

    @classmethod
    def _extract_valid_tv_sms(cls, tv_client, verification) -> Optional[dict]:
        """Checks TextVerified SMS inbox for a verification and returns the first valid SMS dict, or None."""
        import datetime
        items = list(tv_client.sms.list(verification) or [])
        if not items:
            return None

        v_created = getattr(verification, 'created_at', None)
        valid_sms = None
        for cand in items:
            if v_created and hasattr(cand, 'created_at') and cand.created_at:
                c_dt = cand.created_at
                if c_dt.tzinfo is None:
                    c_dt = c_dt.replace(tzinfo=datetime.timezone.utc)
                vc_dt = v_created
                if vc_dt.tzinfo is None:
                    vc_dt = vc_dt.replace(tzinfo=datetime.timezone.utc)
                # Allow 15s leniency for network/server clock skew
                if (c_dt - vc_dt).total_seconds() >= -15:
                    valid_sms = cand
                    break
            else:
                valid_sms = cand
                break

        if not valid_sms:
            return None

        raw_code = getattr(valid_sms, 'parsed_code', None)
        raw_text = getattr(valid_sms, 'sms_content', None) or ""
        code = raw_code or cls._extract_code_from_text(raw_text)
        if not code and raw_text:
            code = raw_text.strip()
        sms_id = getattr(valid_sms, 'id', str(len(items)))
        return {
            'has_sms': True,
            'sms_code': code,
            'full_sms': raw_text or (f"Your verification code is: {code}" if code else "Verification code received."),
            'provider_sms_id': sms_id
        }

    @classmethod
    def cancel_order(cls, provider_order_id: str) -> dict:
        """Cancels order with provider and verifies TextVerified actually cancelled it before allowing a refund."""
        import datetime
        if provider_order_id and str(provider_order_id).startswith('TXTV-'):
            tv_id = str(provider_order_id)[5:]
            if tv_id.startswith('DEMO-'):
                return {'success': True}
            tv_client = cls.get_textverified_client()
            if not tv_client:
                return {'success': False, 'message': 'Verification carrier client unavailable.'}

            try:
                verification = tv_client.verifications.details(tv_id)
                st = (verification.state.value if hasattr(verification.state, 'value') else str(verification.state)).lower()

                # 1. Always check if SMS already arrived on TextVerified first
                sms_hit = cls._extract_valid_tv_sms(tv_client, verification)
                if sms_hit:
                    sms_hit.update({
                        'success': False,
                        'already_received': True,
                        'message': 'Cannot cancel order: verification code has already arrived.'
                    })
                    return sms_hit

                # 2. Already cancelled or expired on TextVerified without SMS -> safe to refund
                if any(k in st for k in ('cancel', 'expir', 'timed')):
                    return {'success': True, 'already_cancelled': True}

                # 3. Completed on TextVerified -> never refund
                if 'complet' in st:
                    return {
                        'success': False,
                        'already_received': True,
                        'message': 'Cannot cancel order: verification has already completed on the carrier.'
                    }

                # Check if verification has already passed its TextVerified ends_at without completing
                ends_at = getattr(verification, 'ends_at', None)
                if ends_at:
                    if ends_at.tzinfo is None:
                        ends_at = ends_at.replace(tzinfo=datetime.timezone.utc)
                    if datetime.datetime.now(datetime.timezone.utc) >= ends_at:
                        # Window ended on TextVerified with no SMS; try cancel or allow refund
                        try:
                            tv_client.verifications.cancel(tv_id)
                        except Exception:
                            pass
                        return {'success': True, 'already_cancelled': True}

                # 4. Check TextVerified's can_cancel flag before calling cancel
                can_cancel = getattr(getattr(verification, 'cancel', None), 'can_cancel', None)
                if can_cancel is False:
                    return {
                        'success': False,
                        'cannot_cancel': True,
                        'message': 'Carrier policy: early cancellation is not permitted right now. Please wait for the SMS or expiration.'
                    }

                # 5. Execute cancel on TextVerified, then re-verify state
                cancel_err = None
                try:
                    tv_client.verifications.cancel(tv_id)
                except Exception as ce:
                    cancel_err = str(ce)

                v_after = tv_client.verifications.details(tv_id)
                st_after = (v_after.state.value if hasattr(v_after.state, 'value') else str(v_after.state)).lower()
                if any(k in st_after for k in ('cancel', 'expir', 'timed')):
                    return {'success': True}

                sms_after = cls._extract_valid_tv_sms(tv_client, v_after)
                if sms_after:
                    sms_after.update({
                        'success': False,
                        'already_received': True,
                        'message': 'Cannot cancel order: verification code arrived just before cancellation.'
                    })
                    return sms_after

                if 'complet' in st_after:
                    return {
                        'success': False,
                        'already_received': True,
                        'message': 'Cannot cancel order: verification has already completed on the carrier.'
                    }

                return {
                    'success': False,
                    'cannot_cancel': True,
                    'message': cancel_err or f'Carrier did not confirm cancellation (state: {st_after}).'
                }
            except Exception as e:
                err_low = str(e).lower()
                if '404' in err_low or 'not found' in err_low:
                    return {'success': True, 'not_found': True}
                print(f"[SIMProviderService] TextVerified cancel_order error: {e}")
                return {'success': False, 'message': f'Carrier cancellation check failed: {e}'}

        client = cls.get_client()
        if client.is_configured and provider_order_id and not str(provider_order_id).startswith('SIM-') and not str(provider_order_id).startswith('USCA-'):
            return client.cancel_order(str(provider_order_id))
        return {'success': True}

    @classmethod
    def safe_cancel_and_refund(cls, order: dict, user_id: str, reason: str, is_react: bool = False) -> dict:
        """Cancels an order with the upstream carrier FIRST, saves any newly arrived SMS instead of
        refunding if a code arrived, and only refunds the user wallet when cancellation is confirmed.
        """
        from app.services.db_service import DBService

        order_id = order.get('id') or order.get('order_reference')
        prov_id = str(order.get('provider_order_id') or '')

        if not is_react and prov_id and not prov_id.startswith('SIM-') and not prov_id.startswith('USCA-'):
            is_txtv = prov_id.startswith('TXTV-')
            cancel_res = cls.cancel_order(prov_id)

            if cancel_res.get('already_received'):
                if cancel_res.get('sms_code') or cancel_res.get('full_sms'):
                    code = cancel_res.get('sms_code') or cancel_res.get('full_sms')
                    text = cancel_res.get('full_sms') or f"Your verification code is: {code}"
                    DBService.update_order_sms(
                        order_id=order_id,
                        sms_code=code,
                        full_sms=text,
                        sender=order.get('service_name', 'Verification'),
                        provider_sms_id=cancel_res.get('provider_sms_id', '')
                    )
                return {
                    'success': False,
                    'already_received': True,
                    'sms_code': cancel_res.get('sms_code'),
                    'full_sms': cancel_res.get('full_sms'),
                    'message': cancel_res.get('message') or 'Cannot cancel order: verification code has already arrived.'
                }

            if not cancel_res.get('success'):
                raw_err = str(cancel_res.get('message', '')).lower()
                if is_txtv:
                    # Never refund a TextVerified order if TextVerified did not confirm cancellation
                    return {
                        'success': False,
                        'message': cancel_res.get('message') or 'Carrier did not permit cancellation for this order.'
                    }
                # For SMSCode, double-check if SMS arrived before allowing expired/not-found fallback
                sms_chk = cls.check_sms(order_id)
                if sms_chk.get('has_sms') and (sms_chk.get('sms_code') or sms_chk.get('full_sms')):
                    code = sms_chk.get('sms_code') or sms_chk.get('full_sms')
                    text = sms_chk.get('full_sms') or f"Your verification code is: {code}"
                    DBService.update_order_sms(
                        order_id=order_id,
                        sms_code=code,
                        full_sms=text,
                        sender=order.get('service_name', 'Verification'),
                        provider_sms_id=sms_chk.get('provider_sms_id', '')
                    )
                    return {
                        'success': False,
                        'already_received': True,
                        'sms_code': code,
                        'full_sms': text,
                        'message': 'Cannot cancel order: verification code has already arrived.'
                    }
                if not ('not found' in raw_err or 'timed' in raw_err or 'expired' in raw_err or 'cancel' in raw_err):
                    return {
                        'success': False,
                        'message': cancel_res.get('message') or 'Unable to cancel order with carrier.'
                    }

        return DBService.refund_order(order_id, user_id, reason=reason)

    @classmethod
    def finish_order(cls, provider_order_id: str) -> dict:
        """Finishes order with 5sim."""
        client = cls.get_client()
        if client.is_configured and provider_order_id and not provider_order_id.startswith('SIM-'):
            return client.finish_order(provider_order_id)
        return {'success': True}

    @classmethod
    def ban_order(cls, provider_order_id: str) -> dict:
        """Bans order with provider and triggers refund."""
        client = cls.get_client()
        if client.is_configured and provider_order_id and not provider_order_id.startswith('SIM-'):
            return client.ban_order(provider_order_id)
        return {'success': True}

    # =========================================================================
    # Dedicated US & Canada Reliability Service (Tiers, Packages, Providers)
    # =========================================================================
    US_CANADA_PACKAGES = [
        {
            'id': 'basic_pool',
            'name': 'Basic Package',
            'badge': 'Economy',
            'badge_class': 'badge-neutral',
            'description': 'Standard pool virtual numbers with automatic carrier rotation. Ideal for general platform verifications and everyday accounts.',
            'features': [
                'Cheapest high-availability virtual routes',
                'Multi-carrier rotation for maximum availability',
                'Instant auto-refund to wallet if no SMS received'
            ],
            'price_range_label': '₦800 – ₦3,000',
            'price_range_usd': '$0.50 – $1.85',
        },
        {
            'id': 'reliable_non_voip',
            'name': 'Reliable Package',
            'badge': 'Recommended',
            'badge_class': 'badge-brand',
            'description': 'Screened 100% Non-VoIP real cellular lines (AT&T, Verizon, T-Mobile). Supports number reactivation to request additional OTP codes on the same number.',
            'features': [
                '100% Non-VoIP real cellular carrier numbers',
                'Screened unbanned guarantee for WhatsApp & Banking',
                'Supports reactivation for additional OTP codes',
                'Dedicated 1-to-1 reliable carrier routing',
                'Instant auto-refund to wallet if no SMS received'
            ],
            'price_range_label': '₦4,000 – ₦6,000',
            'price_range_usd': '$2.50 – $3.75',
        },
    ]

    FIVESIM_US_SERVICES_WITH_ROUTES = [
        {'id': 'whatsapp_virtual28', 'service_name': 'WhatsApp', 'service_code': 'whatsapp', 'operator': 'virtual28', 'name': 'WhatsApp', 'quality': 'Economy Pool', 'price_usd': 1.92},
        {'id': 'wabiz_virtual28', 'service_name': 'WhatsApp Business', 'service_code': 'whatsapp', 'operator': 'virtual28', 'name': 'WhatsApp Business', 'quality': 'Economy Pool', 'price_usd': 1.92},
        {'id': 'telegram_virtual28', 'service_name': 'Telegram', 'service_code': 'telegram', 'operator': 'virtual28', 'name': 'Telegram', 'quality': 'Economy Pool', 'price_usd': 0.89},
        {'id': 'google_virtual28', 'service_name': 'Google / Gmail / YouTube', 'service_code': 'google', 'operator': 'virtual28', 'name': 'Google / Gmail / YouTube', 'quality': 'Economy Pool', 'price_usd': 0.38},
        {'id': 'openai_virtual63', 'service_name': 'OpenAI / ChatGPT', 'service_code': 'openai', 'operator': 'virtual63', 'name': 'OpenAI / ChatGPT', 'quality': 'Economy Pool', 'price_usd': 0.15},
        {'id': 'instagram_virtual8', 'service_name': 'Instagram', 'service_code': 'instagram', 'operator': 'virtual8', 'name': 'Instagram', 'quality': 'Economy Pool', 'price_usd': 0.15},
        {'id': 'twitter_virtual8', 'service_name': 'Twitter / X', 'service_code': 'twitter', 'operator': 'virtual8', 'name': 'Twitter / X', 'quality': 'Economy Pool', 'price_usd': 0.20},
        {'id': 'tiktok_virtual8', 'service_name': 'TikTok', 'service_code': 'tiktok', 'operator': 'virtual8', 'name': 'TikTok', 'quality': 'Economy Pool', 'price_usd': 0.15},
        {'id': 'fb_virtual8', 'service_name': 'Facebook', 'service_code': 'facebook', 'operator': 'virtual8', 'name': 'Facebook', 'quality': 'Economy Pool', 'price_usd': 0.15},
        {'id': 'tinder_virtual8', 'service_name': 'Tinder', 'service_code': 'tinder', 'operator': 'virtual8', 'name': 'Tinder', 'quality': 'Economy Pool', 'price_usd': 0.55},
        {'id': 'apple_virtual8', 'service_name': 'Apple ID / iCloud', 'service_code': 'apple', 'operator': 'virtual8', 'name': 'Apple ID / iCloud', 'quality': 'Economy Pool', 'price_usd': 0.40},
        {'id': 'paypal_virtual8', 'service_name': 'PayPal', 'service_code': 'paypal', 'operator': 'virtual8', 'name': 'PayPal', 'quality': 'Economy Pool', 'price_usd': 0.85},
        {'id': 'amazon_virtual8', 'service_name': 'Amazon', 'service_code': 'amazon', 'operator': 'virtual8', 'name': 'Amazon', 'quality': 'Economy Pool', 'price_usd': 0.35},
        {'id': 'uber_virtual8', 'service_name': 'Uber / Lyft', 'service_code': 'uber', 'operator': 'virtual8', 'name': 'Uber / Lyft', 'quality': 'Economy Pool', 'price_usd': 0.30},
        {'id': 'discord_virtual8', 'service_name': 'Discord', 'service_code': 'discord', 'operator': 'virtual8', 'name': 'Discord', 'quality': 'Economy Pool', 'price_usd': 0.25},
        {'id': 'other_virtual8', 'service_name': 'Other Platforms', 'service_code': 'other', 'operator': 'virtual8', 'name': 'Other Platforms', 'quality': 'Economy Pool', 'price_usd': 0.40},
    ]

    TEXTVERIFIED_US_SERVICES = [
        {'id': 'tv_whatsapp', 'service_name': 'WhatsApp', 'service_code': 'whatsapp', 'name': 'WhatsApp (Dedicated Non-VoIP Line)', 'price_usd': 2.50},
        {'id': 'tv_wabiz', 'service_name': 'WhatsApp Business', 'service_code': 'whatsapp', 'name': 'WhatsApp Business (Dedicated Non-VoIP)', 'price_usd': 2.75},
        {'id': 'tv_bank', 'service_name': 'Bank Verification', 'service_code': 'bank', 'name': 'Bank Verification (Chase, Wells Fargo, Chime)', 'price_usd': 3.50},
        {'id': 'tv_fintech', 'service_name': 'PayPal / CashApp / Venmo / Zelle', 'service_code': 'paypal', 'name': 'PayPal / CashApp / Venmo / Zelle', 'price_usd': 3.25},
        {'id': 'tv_google', 'service_name': 'Google / Gmail / YouTube', 'service_code': 'google', 'name': 'Google / Gmail / YouTube (Dedicated Cellular)', 'price_usd': 2.50},
        {'id': 'tv_telegram', 'service_name': 'Telegram', 'service_code': 'telegram', 'name': 'Telegram (Dedicated Cellular Line)', 'price_usd': 2.60},
        {'id': 'tv_openai', 'service_name': 'OpenAI / ChatGPT / Codex', 'service_code': 'openai', 'name': 'OpenAI / ChatGPT (Dedicated Cellular)', 'price_usd': 2.75},
        {'id': 'tv_apple', 'service_name': 'Apple ID / iCloud', 'service_code': 'apple', 'name': 'Apple ID / iCloud (Dedicated Cellular)', 'price_usd': 2.80},
        {'id': 'tv_tinder', 'service_name': 'Tinder / Bumble / Hinge', 'service_code': 'tinder', 'name': 'Tinder / Bumble / Hinge', 'price_usd': 2.75},
        {'id': 'tv_uber', 'service_name': 'Uber / Lyft', 'service_code': 'uber', 'name': 'Uber / Lyft (Dedicated Cellular)', 'price_usd': 2.60},
        {'id': 'tv_facebook', 'service_name': 'Facebook / Instagram', 'service_code': 'facebook', 'name': 'Facebook / Instagram (Real Cellular)', 'price_usd': 2.50},
        {'id': 'tv_twitter', 'service_name': 'Twitter / X', 'service_code': 'twitter', 'name': 'Twitter / X (Real Cellular Line)', 'price_usd': 2.50},
        {'id': 'tv_amazon', 'service_name': 'Amazon / AWS', 'service_code': 'amazon', 'name': 'Amazon / AWS Verification', 'price_usd': 2.50},
        {'id': 'tv_discord', 'service_name': 'Discord', 'service_code': 'discord', 'name': 'Discord Phone Verification', 'price_usd': 2.50},
        {'id': 'tv_craigslist', 'service_name': 'Craigslist', 'service_code': 'craigslist', 'name': 'Craigslist (Non-VoIP Dedicated)', 'price_usd': 2.75},
        {'id': 'tv_microsoft', 'service_name': 'Microsoft / Outlook / Office365', 'service_code': 'microsoft', 'name': 'Microsoft / Outlook / Office365', 'price_usd': 2.50},
        {'id': 'tv_other', 'service_name': 'Other Platforms', 'service_code': 'other', 'name': 'Other Platforms (Guaranteed Cellular)', 'price_usd': 2.75},
    ]

    _cached_5sim_us_services_raw = None
    _cached_textverified_us_services_raw = None

    @classmethod
    def _load_raw_5sim_us_services(cls) -> list:
        if cls._cached_5sim_us_services_raw is not None:
            return cls._cached_5sim_us_services_raw

        raw = []
        # 1. Attempt loading directly from Supabase database table service_catalog
        try:
            from app.services.supabase_client import get_supabase_admin
            admin = get_supabase_admin()
            if admin:
                res = admin.table('service_catalog').select('*').eq('country_code', 'US').eq('is_active', True).execute()
                if res.data and len(res.data) > 0:
                    for row in res.data:
                        raw.append({
                            'id': f"{row['service_code']}_us",
                            'service_name': row['service_name'],
                            'service_code': row['service_code'],
                            'operator': row.get('operator') or 'standard',
                            'name': row['service_name'],
                            'quality': 'Economy Pool',
                            'price_usd': float(row.get('retail_price') or 1.00),
                            'base_cost_usd': float(row.get('provider_cost') or 0.20),
                            'count': int(row.get('available_count') or 100)
                        })
        except Exception as e:
            print(f"[SIMProviderService] Error querying service_catalog from Supabase: {e}")

        # 2. Fallback to cached JSON file if DB query returned nothing
        if not raw:
            import json
            import os
            data_path = os.path.join(os.path.dirname(__file__), '..', 'data', '5sim_us_services.json')
            if os.path.exists(data_path):
                try:
                    with open(data_path, 'r', encoding='utf-8') as f:
                        raw = json.load(f)
                except Exception as e:
                    print(f"[SIMProviderService] Error loading 5sim_us_services.json: {e}")

        if not raw:
            raw = cls.FIVESIM_US_SERVICES_WITH_ROUTES

        # Deduplicate to single selected option per service code
        grouped = {}
        for item in raw:
            sc = item.get('service_code')
            if not sc:
                continue
            if sc not in grouped:
                grouped[sc] = []
            grouped[sc].append(item)

        cheapest_list = []
        for sc, items in grouped.items():
            best = dict(items[0])
            svc_name = best.get('service_name') or best.get('name') or sc.title()
            best['name'] = svc_name
            best['service_name'] = svc_name
            best['quality'] = 'Economy Pool'
            cheapest_list.append(best)

        # Priority ordering: popular services top, then alphabetical, Any Other at bottom
        POPULAR_KEYS = {
            'wa': 1, 'wa_biz': 2, 'whatsapp': 1, 'telegram': 3, 'tg': 3, 'google': 4, 'go': 4,
            'instagram': 5, 'ig': 5, 'twitter': 6, 'tw': 6, 'openai': 7, 'dr': 7, 'tiktok': 8, 'lf': 8,
            'facebook': 9, 'fb': 9, 'tinder': 10, 'oi': 10, 'apple': 11, 'wx': 11, 'discord': 12, 'ds': 12,
            'uber': 13, 'ub': 13, 'amazon': 14, 'am': 14, 'netflix': 15, 'nf': 15, 'paypal': 16, 'ts': 16,
            'ot': 99, 'other': 99
        }
        cheapest_list.sort(key=lambda x: (
            0 if POPULAR_KEYS.get(str(x.get('service_code')).lower(), 50) < 50 else (2 if POPULAR_KEYS.get(str(x.get('service_code')).lower()) == 99 else 1),
            POPULAR_KEYS.get(str(x.get('service_code')).lower(), 50),
            str(x.get('service_name', '')).lower()
        ))
        cls._cached_5sim_us_services_raw = cheapest_list
        return cls._cached_5sim_us_services_raw

    _cached_smscode_us_services_raw = None
    _cached_raw_usa_core = None
    _cached_raw_usa_other = None

    @classmethod
    def clear_all_caches(cls):
        """Clears all in-memory static caches so updated settings, price overrides, and catalog reflect immediately."""
        cls._cached_dynamic_catalog = None
        cls._cached_dynamic_catalog_key = None
        cls._cached_raw_catalog = None
        cls._cached_raw_usa_core = None
        cls._cached_raw_usa_other = None
        cls._cached_smscode_us_services_raw = None
        cls._cached_5sim_us_services = None
        cls._cached_textverified_us_services = None
        cls._cached_textverified_us_services_raw = None
        cls._cached_whatsapp_operators = None
        cls._cached_telegram_operators = None

    @classmethod
    def get_smscode_us_services(cls, apply_markup: bool = True) -> list:
        """Loads the 10 core USA services from app/data/usa_core_services.json with multiple operators per service,
        plus all 1,226 non-core services with 2 server routes, applying dynamic admin markup and price overrides.
        """
        import json
        if cls._cached_raw_usa_core is None:
            data_path = os.path.join(os.path.dirname(__file__), '..', 'data', 'usa_core_services.json')
            if not os.path.exists(data_path):
                return cls.FIVESIM_US_SERVICES_WITH_ROUTES
            try:
                with open(data_path, 'r', encoding='utf-8') as f:
                    cls._cached_raw_usa_core = json.load(f)
            except Exception as e:
                print(f"[SIMProviderService] Error loading usa_core_services.json: {e}")
                return cls.FIVESIM_US_SERVICES_WITH_ROUTES

        raw_map = cls._cached_raw_usa_core

        pct = 0.0
        floor = 0.0
        overrides = {}
        overrides_ngn = {}
        rate = 1600.00
        if apply_markup:
            try:
                from app.services.settings_service import SettingsService
                pct, floor = SettingsService.get_smscode_markup()
                rate = SettingsService.get_usd_ngn_rate()
                all_overrides = SettingsService.get_price_overrides()
                for o in all_overrides:
                    if o.get('provider_type') in ('smscode', 'virtualsms', '5sim', 'all') and o.get('is_active', True) and o.get('service_code'):
                        code = o['service_code'].strip().lower()
                        overrides[code] = float(o['override_price_usd'])
                        if o.get('override_price_ngn') is not None and float(o['override_price_ngn']) > 0:
                            overrides_ngn[code] = float(o['override_price_ngn'])
            except Exception:
                pct, floor = 0.0, 0.0

        mult = 1.0 + (pct / 100.0)

        ORDER = ['whatsapp', 'telegram', 'google-youtube-gmail', 'instagram-threads', 'twitter', 'facebook', 'openai', 'tiktok-douyin', 'discord', 'apple']
        DISPLAY_NAMES = {
            'whatsapp': 'WhatsApp',
            'telegram': 'Telegram',
            'google-youtube-gmail': 'Google / Gmail / YouTube',
            'instagram-threads': 'Instagram / Threads',
            'twitter': 'Twitter / X',
            'facebook': 'Facebook / Meta',
            'openai': 'OpenAI / ChatGPT',
            'tiktok-douyin': 'TikTok',
            'discord': 'Discord',
            'apple': 'Apple ID / iCloud'
        }

        services_list = []
        for key in ORDER:
            data = raw_map.get(key)
            if not data:
                continue
            sc = key
            std_code = {
                'google-youtube-gmail': 'google',
                'instagram-threads': 'instagram',
                'tiktok-douyin': 'tiktok'
            }.get(sc, sc)

            svc_name = DISPLAY_NAMES.get(key, data.get('service_name', key.title()))
            raw_ops = data.get('operators', [])

            processed_ops = []
            for op in raw_ops:
                base_cost = float(op.get('base_price_usd', 0.50))
                op_code = (op.get('operator_code') or '').strip().lower()
                op_id = op.get('operator_id')
                op_id_str = str(op_id) if op_id is not None else ''

                # Remove 'any' / 'Basic Operator' under US WhatsApp
                if std_code == 'whatsapp' and (op_code in ('any', 'basic') or op_id == 0):
                    continue

                # Check operator-specific override first (e.g. 'whatsapp:any', 'whatsapp:tmobile', 'whatsapp:125')
                op_override = None
                op_override_ngn = None
                for k in (f"{std_code}:{op_code}", f"{std_code}:{op_id_str}", f"{sc}:{op_code}", f"{sc}:{op_id_str}"):
                    if k in overrides:
                        op_override = overrides[k]
                        op_override_ngn = overrides_ngn.get(k)
                        break

                if op_override is not None:
                    op_retail = op_override
                    if op_override_ngn is not None:
                        op_retail_ngn = round(op_override_ngn, 2)
                        op_retail = round(op_retail_ngn / rate, 4)
                    else:
                        op_retail_ngn = round(op_retail * rate, 2)
                elif std_code == 'whatsapp':
                    # WhatsApp uses per-operator pricing; if no operator override set, use operator auto-markup
                    if not apply_markup:
                        op_retail = round(base_cost, 2)
                    elif pct <= 0.0 and floor <= 0.0:
                        op_retail = round(base_cost, 2)
                    else:
                        profit = max(base_cost * (pct / 100.0), floor)
                        op_retail = round(base_cost + profit, 2)
                    op_retail_ngn = round(op_retail * rate, 2)
                elif f"us:{std_code}" in overrides:
                    op_retail = overrides[f"us:{std_code}"]
                    op_retail_ngn = round(overrides_ngn.get(f"us:{std_code}", op_retail * rate), 2)
                elif f"us:{sc}" in overrides:
                    op_retail = overrides[f"us:{sc}"]
                    op_retail_ngn = round(overrides_ngn.get(f"us:{sc}", op_retail * rate), 2)
                elif std_code in overrides:
                    op_retail = overrides[std_code]
                    op_retail_ngn = round(overrides_ngn.get(std_code, op_retail * rate), 2)
                elif sc in overrides:
                    op_retail = overrides[sc]
                    op_retail_ngn = round(overrides_ngn.get(sc, op_retail * rate), 2)
                elif "us:all" in overrides:
                    op_retail = overrides["us:all"]
                    op_retail_ngn = round(overrides_ngn.get("us:all", op_retail * rate), 2)
                elif f"all:{std_code}" in overrides:
                    op_retail = overrides[f"all:{std_code}"]
                    op_retail_ngn = round(overrides_ngn.get(f"all:{std_code}", op_retail * rate), 2)
                elif f"all:{sc}" in overrides:
                    op_retail = overrides[f"all:{sc}"]
                    op_retail_ngn = round(overrides_ngn.get(f"all:{sc}", op_retail * rate), 2)
                elif "all:all" in overrides:
                    op_retail = overrides["all:all"]
                    op_retail_ngn = round(overrides_ngn.get("all:all", op_retail * rate), 2)
                elif not apply_markup:
                    op_retail = round(base_cost, 2)
                    op_retail_ngn = round(op_retail * rate, 2)
                elif pct <= 0.0 and floor <= 0.0:
                    op_retail = round(base_cost, 2)
                    op_retail_ngn = round(op_retail * rate, 2)
                else:
                    profit = max(base_cost * (pct / 100.0), floor)
                    op_retail = round(base_cost + profit, 2)
                    op_retail_ngn = round(op_retail * rate, 2)

                clean_op = dict(op)
                clean_op['base_cost_usd'] = base_cost
                clean_op['price_usd'] = op_retail
                clean_op['price'] = op_retail
                clean_op['price_ngn'] = op_retail_ngn
                clean_op['formatted_usd'] = f"${op_retail:.2f}"
                clean_op['formatted_ngn'] = f"₦{op_retail_ngn:,.2f}"

                raw_name = op.get('operator_name', '')
                if op_code in ('any', 'basic') or raw_name.lower() in ('basic operator', 'any'):
                    clean_op['operator_name'] = 'Basic Operator'
                    clean_op['is_basic'] = True
                elif 'tmobile' in op_code or 't-mobile' in raw_name.lower():
                    clean_op['is_tmobile'] = True
                    clean_op['operator_name'] = 'T-Mobile'
                elif 'at_t' in op_code or 'at&t' in raw_name.lower():
                    clean_op['operator_name'] = 'AT&T'
                elif 'verizon' in op_code or 'verizon' in raw_name.lower():
                    clean_op['operator_name'] = 'Verizon'
                elif 'mint' in op_code or 'mint' in raw_name.lower():
                    clean_op['operator_name'] = 'Mint Mobile'
                elif 'textnow' in op_code or 'textnow' in raw_name.lower():
                    clean_op['operator_name'] = 'TextNow'
                elif 'us_mobile' in op_code or 'us mobile' in raw_name.lower():
                    clean_op['operator_name'] = 'US Mobile'
                elif 'physic' in raw_name.lower():
                    clean_op['operator_name'] = 'Physical SIM Route'
                processed_ops.append(clean_op)

            # Sort operators: Basic Operator first if available, then T-Mobile, then remaining by price ascending
            processed_ops.sort(key=lambda o: (0 if o.get('is_basic') else (1 if o.get('is_tmobile') else 2), o['price_usd']))

            default_op = processed_ops[0] if processed_ops else {}

            item = {
                'id': f"{std_code}_basic",
                'service_name': svc_name,
                'name': svc_name,
                'service_code': std_code,
                'catalog_slug': sc,
                'quality': 'Economy Pool',
                'is_core': True,
                'price_usd': default_op.get('price_usd', 1.00),
                'price_ngn': default_op.get('price_ngn', round(1.00 * rate, 2)),
                'base_cost_usd': default_op.get('base_cost_usd', 0.50),
                'operator': default_op.get('operator_name', 'T-Mobile'),
                'operator_id': default_op.get('operator_id', 125),
                'catalog_product_id': default_op.get('catalog_product_id'),
                'cheapest_product_id': default_op.get('cheapest_product_id'),
                'operators': processed_ops,
                'available': sum(op.get('available', 0) for op in processed_ops)
            }
            services_list.append(item)

        # Append non-core services from usa_other_services.json
        if cls._cached_raw_usa_other is None:
            other_path = os.path.join(os.path.dirname(__file__), '..', 'data', 'usa_other_services.json')
            if os.path.exists(other_path):
                try:
                    with open(other_path, 'r', encoding='utf-8') as f:
                        cls._cached_raw_usa_other = json.load(f)
                except Exception as e:
                    print(f"[SIMProviderService] Error loading usa_other_services.json: {e}")
                    cls._cached_raw_usa_other = {}
            else:
                cls._cached_raw_usa_other = {}

        other_map = cls._cached_raw_usa_other
        if other_map:
            sorted_keys = sorted(other_map.keys(), key=lambda k: other_map[k].get('service_name', k).lower())
            for key in sorted_keys:
                entry = other_map[key]
                s_code = entry.get('service_code') or key
                s_name = entry.get('service_name') or key.title()
                raw_ops = entry.get('operators', [])

                processed_ops = []
                for op in raw_ops:
                    base_cost = float(op.get('base_price_usd', 0.20))
                    if f"us:{s_code}" in overrides:
                        op_retail = overrides[f"us:{s_code}"]
                    elif f"us:{key}" in overrides:
                        op_retail = overrides[f"us:{key}"]
                    elif s_code in overrides:
                        op_retail = overrides[s_code]
                    elif key in overrides:
                        op_retail = overrides[key]
                    elif "us:all" in overrides:
                        op_retail = overrides["us:all"]
                    elif f"all:{s_code}" in overrides:
                        op_retail = overrides[f"all:{s_code}"]
                    elif f"all:{key}" in overrides:
                        op_retail = overrides[f"all:{key}"]
                    elif "all:all" in overrides:
                        op_retail = overrides["all:all"]
                    elif not apply_markup or (pct <= 0.0 and floor <= 0.0):
                        op_retail = round(base_cost, 2)
                    else:
                        profit = max(base_cost * (pct / 100.0), floor)
                        op_retail = round(base_cost + profit, 2)

                    clean_op = dict(op)
                    clean_op['base_cost_usd'] = base_cost
                    clean_op['price_usd'] = op_retail
                    clean_op['price'] = op_retail
                    clean_op['price_ngn'] = round(op_retail * rate, 2)
                    clean_op['formatted_usd'] = f"${op_retail:.2f}"
                    clean_op['formatted_ngn'] = f"₦{round(op_retail * rate, 2):,.2f}"
                    processed_ops.append(clean_op)

                if not processed_ops:
                    continue

                default_op = processed_ops[0]
                services_list.append({
                    'id': f"{s_code}_basic",
                    'service_name': s_name,
                    'name': s_name,
                    'service_code': s_code,
                    'catalog_slug': key,
                    'quality': 'Economy Pool',
                    'is_core': False,
                    'price_usd': default_op.get('price_usd', 0.50),
                    'price_ngn': default_op.get('price_ngn', round(default_op.get('price_usd', 0.50) * rate, 2)),
                    'base_cost_usd': default_op.get('base_cost_usd', 0.20),
                    'operator': default_op.get('operator_name', 'Server Route 1 (Primary)'),
                    'operator_id': default_op.get('operator_id', 1),
                    'catalog_product_id': default_op.get('catalog_product_id'),
                    'cheapest_product_id': default_op.get('cheapest_product_id'),
                    'operators': processed_ops,
                    'available': sum(op.get('available', 0) for op in processed_ops)
                })

        return services_list

    @classmethod
    def get_5sim_us_services(cls, apply_markup: bool = True) -> list:
        """Alias for get_smscode_us_services."""
        return cls.get_smscode_us_services(apply_markup=apply_markup)

    @classmethod
    def _load_raw_textverified_us_services(cls) -> list:
        if cls._cached_textverified_us_services_raw is not None:
            return cls._cached_textverified_us_services_raw

        import json
        import os
        data_path = os.path.join(os.path.dirname(__file__), '..', 'data', 'textverified_us_services.json')
        if os.path.exists(data_path):
            try:
                with open(data_path, 'r', encoding='utf-8') as f:
                    cls._cached_textverified_us_services_raw = json.load(f)
                    return cls._cached_textverified_us_services_raw
            except Exception as e:
                print(f"[SIMProviderService] Error loading textverified_us_services.json: {e}")

        return cls.TEXTVERIFIED_US_SERVICES

    @classmethod
    def get_textverified_us_services(cls, apply_markup: bool = True) -> list:
        """Loads full catalog of TextVerified USA services with dynamic admin markup and price overrides applied."""
        raw_list = cls._load_raw_textverified_us_services()
        if not apply_markup:
            return raw_list

        rate = 1600.00
        overrides = {}
        overrides_ngn = {}
        try:
            from app.services.settings_service import SettingsService
            pct, floor = SettingsService.get_textverified_markup()
            rate = SettingsService.get_usd_ngn_rate()
            all_overrides = SettingsService.get_price_overrides()
            for o in all_overrides:
                if o.get('provider_type') in ('textverified', 'all') and o.get('is_active', True) and o.get('service_code'):
                    code = o['service_code'].strip().lower()
                    overrides[code] = float(o['override_price_usd'])
                    if o.get('override_price_ngn') is not None and float(o['override_price_ngn']) > 0:
                        overrides_ngn[code] = float(o['override_price_ngn'])
        except Exception:
            pct, floor = 25.0, 0.50
            overrides = {}
            overrides_ngn = {}

        mult = 1.0 + (pct / 100.0)
        marked = []
        for s in raw_list:
            item = dict(s)
            base = float(s.get('price_usd') or 0.50)
            item['base_cost_usd'] = base
            sc = str(s.get('service_code') or '').strip().lower()
            if sc in overrides:
                item['price_usd'] = overrides[sc]
                item['is_override'] = True
            elif pct <= 0.0 and floor <= 0.0:
                item['price_usd'] = round(base, 2)
            else:
                profit = max(base * (pct / 100.0), floor)
                item['price_usd'] = round(base + profit, 2)

            if sc in overrides_ngn:
                item['price_ngn'] = overrides_ngn[sc]
            else:
                item['price_ngn'] = round(item['price_usd'] * rate, 2)
            marked.append(item)
        return marked

    @classmethod
    def get_us_canada_config(cls) -> dict:
        """Returns the packages and service offerings for the US page with dynamic price ranges."""
        basic_services = cls.get_smscode_us_services()
        premium_services = cls.get_textverified_us_services()

        from app.services.settings_service import SettingsService
        try:
            rate = SettingsService.get_usd_ngn_rate()
        except Exception:
            rate = 1600.00

        basic_prices = [s['price_usd'] for s in basic_services if s.get('price_usd')]
        prem_prices = [s['price_usd'] for s in premium_services if s.get('price_usd')]

        packages = []
        for p in cls.US_CANADA_PACKAGES:
            p_copy = dict(p)
            if p['id'] == 'basic_pool' and basic_prices:
                min_p, max_p = min(basic_prices), max(basic_prices)
                p_copy['price_range_usd'] = f"${min_p:.2f} – ${max_p:.2f}"
                p_copy['price_range_label'] = f"₦{int(min_p * rate):,} – ₦{int(max_p * rate):,}"
            elif p['id'] == 'reliable_non_voip' and prem_prices:
                min_p, max_p = min(prem_prices), max(prem_prices)
                p_copy['price_range_usd'] = f"${min_p:.2f} – ${max_p:.2f}"
                p_copy['price_range_label'] = f"₦{int(min_p * rate):,} – ₦{int(max_p * rate):,}"
            packages.append(p_copy)

        return {
            'packages': packages,
            'basic_services': basic_services,
            'premium_services': premium_services,
        }

    @classmethod
    def resolve_us_canada_pricing(cls, service_code: str = None, service_name: str = None, package_id: str = 'basic_pool', operator_id: int = None) -> tuple:
        """Determines authoritative server-side retail price (price_usd, price_ngn) for a US/Canada line."""
        svc_code_clean = (service_code or '').strip().lower()
        svc_name_clean = (service_name or '').strip().lower()

        from app.services.settings_service import SettingsService
        try:
            rate = SettingsService.get_usd_ngn_rate()
        except Exception:
            rate = 1600.00

        if package_id == 'reliable_non_voip':
            tv_services = cls.get_textverified_us_services()
            matched = next(
                (s for s in tv_services if (
                    (s.get('service_code') and s.get('service_code').lower() == svc_code_clean) or
                    (s.get('catalog_slug') and s.get('catalog_slug').lower() == svc_code_clean) or
                    (s.get('service_name') and s.get('service_name').lower() == svc_name_clean) or
                    (s.get('name') and s.get('name').lower() == svc_name_clean)
                )),
                None
            )
            if matched and (matched.get('price_usd') or matched.get('price_ngn')):
                p_ngn = float(matched.get('price_ngn') or 0.0)
                p_usd = float(matched.get('price_usd') or 0.0)
                if p_ngn > 0:
                    p_usd = round(p_ngn / rate, 4)
                elif p_usd > 0:
                    p_ngn = round(p_usd * rate, 2)
                return p_usd, p_ngn
            return 1.50, round(1.50 * rate, 2)
        else:
            basic_services = cls.get_smscode_us_services()
            matched = next(
                (s for s in basic_services if (
                    (s.get('service_code') and s.get('service_code').lower() == svc_code_clean) or
                    (s.get('catalog_slug') and s.get('catalog_slug').lower() == svc_code_clean) or
                    (s.get('id') and str(s.get('id')).lower() in (f"{svc_code_clean}_basic", svc_code_clean)) or
                    (s.get('service_name') and s.get('service_name').lower() == svc_name_clean) or
                    (s.get('name') and s.get('name').lower() == svc_name_clean)
                )),
                None
            )
            if matched:
                if operator_id is not None:
                    for op in matched.get('operators', []):
                        if str(op.get('operator_id')) == str(operator_id) or (str(operator_id).lower() in ('0', 'any') and op.get('operator_code') == 'any'):
                            op_ngn = float(op.get('price_ngn') or 0.0)
                            op_p = float(op.get('price_usd') or op.get('price') or 0.0)
                            if op_ngn > 0:
                                op_p = round(op_ngn / rate, 4)
                            elif op_p > 0:
                                op_ngn = round(op_p * rate, 2)
                            if op_p > 0:
                                return op_p, op_ngn
                item_ngn = float(matched.get('price_ngn') or 0.0)
                item_p = float(matched.get('price_usd') or matched.get('price') or 0.0)
                if item_ngn > 0:
                    item_p = round(item_ngn / rate, 4)
                elif item_p > 0:
                    item_ngn = round(item_p * rate, 2)
                if item_p > 0:
                    return item_p, item_ngn
            return 1.25, round(1.25 * rate, 2)

    @classmethod
    def resolve_us_canada_price(cls, service_code: str = None, service_name: str = None, package_id: str = 'basic_pool', operator_id: int = None) -> float:
        """Determines the authoritative server-side retail price (in USD) for a US/Canada line."""
        p_usd, _ = cls.resolve_us_canada_pricing(service_code=service_code, service_name=service_name, package_id=package_id, operator_id=operator_id)
        return p_usd

    @classmethod
    def resolve_catalog_service_price(cls, service_code: str = None, service_name: str = None, country_code: str = 'US') -> float:
        """Looks up the authoritative catalog price for worldwide activation lines."""
        sc = (service_code or '').strip().lower()
        sn = (service_name or '').strip().lower()
        cc_clean = (country_code or 'US').strip().upper()

        # Nigeria WhatsApp: wholesale cost is $0.512 (0.5117)
        if cc_clean in ('NG', 'NGA') and (sc in ('whatsapp', 'wa', 'wa_biz') or 'whatsapp' in sn):
            retail_p, _ = cls.calculate_retail_price(
                base_cost=0.5117,
                service_code='whatsapp',
                provider_type='smscode',
                country_code='NG'
            )
            return retail_p

        cat = cls.get_catalog()
        services = cat.get('services', []) if isinstance(cat, dict) else []

        matched = next((s for s in services if (s.get('code') and s['code'].lower() == sc) or (s.get('name') and s['name'].lower() == sn)), None)
        if matched:
            base = float(matched.get('base_cost') or matched.get('base_price') or matched.get('price') or 0.20)
            retail_p, _ = cls.calculate_retail_price(
                base_cost=base,
                service_code=sc,
                provider_type='smscode',
                country_code=country_code
            )
            return retail_p
        return 1.50

    @classmethod
    def purchase_us_canada_number(
        cls,
        country_code: str = 'US',
        service_name: str = 'WhatsApp',
        package_id: str = 'basic_pool',
        provider_id: str = 'any',
        price: float = None,
        service_code: str = None,
        operator_id: int = None,
        catalog_product_id: int = None,
        product_id: int = None
    ) -> dict:
        """Purchases a US virtual number:
        - basic_pool: routes through SMSCode with selected operator route (T-Mobile, AT&T, Verizon, etc.)
        - reliable_non_voip: routes from dedicated cellular provider
        """
        import random
        import uuid

        cc_clean = 'US'
        country_name = 'United States'
        country_slug = 'usa'

        # Match package
        pkg = next((p for p in cls.US_CANADA_PACKAGES if p['id'] == package_id), cls.US_CANADA_PACKAGES[0])
        order_ref = f"TGS-USCA-{uuid.uuid4().hex[:6].upper()}"

        # Resolve service code
        if not service_code:
            svc_clean = service_name.strip()
            svc_lookup = svc_clean.lower().split('/')[0].strip()
            s_meta = cls.SERVICE_SLUGS.get(svc_lookup)
            service_code = s_meta['code'] if s_meta else svc_lookup.replace(' ', '').lower()
        else:
            svc_clean = service_name.strip()

        # 1. Reliable Non-VoIP / Dedicated Cellular line
        if package_id == 'reliable_non_voip':
            charge_price = float(price) if price and float(price) > 0 else cls.resolve_us_canada_price(service_code=service_code, service_name=svc_clean, package_id='reliable_non_voip')
            tv_client = cls.get_textverified_client()
            if tv_client:
                try:
                    from textverified import NewVerificationRequest, ReservationCapability
                    tv_svc = service_code
                    if service_code in ('google', 'gmail'): tv_svc = 'google'
                    elif service_code in ('whatsapp', 'whatsapp_business'): tv_svc = 'whatsapp'

                    req = NewVerificationRequest(service_name=tv_svc, capability=ReservationCapability.SMS)
                    ver = tv_client.verifications.create(req)
                    exp_iso = None
                    if hasattr(ver, 'ends_at') and ver.ends_at:
                        exp_iso = ver.ends_at.isoformat() if hasattr(ver.ends_at, 'isoformat') else str(ver.ends_at)
                    return {
                        'success': True,
                        'order_reference': order_ref,
                        'phone_number': ver.number,
                        'provider_order_id': f"TXTV-{ver.id}",
                        'country_code': cc_clean,
                        'country_name': country_name,
                        'service_name': f"{svc_clean} (Reliable)",
                        'package_id': 'reliable_non_voip',
                        'package_name': 'Reliable Package',
                        'provider_line': 'Dedicated Cellular',
                        'price': charge_price,
                        'status': 'pending',
                    }
                except Exception as e:
                    print(f"[SIMProviderService] Dedicated carrier line error: {e}")
                    return {'success': False, 'message': 'Dedicated cellular line temporarily busy. Please try again in a moment.'}
            else:
                # Sandbox / demo fallback if API keys are pending
                rand_num = f"+1 (800) {random.randint(200, 899)}-{random.randint(1000, 9999)}"
                return {
                    'success': True,
                    'order_reference': order_ref,
                    'phone_number': rand_num,
                    'provider_order_id': f"TXTV-DEMO-{uuid.uuid4().hex[:8].upper()}",
                    'country_code': cc_clean,
                    'country_name': country_name,
                    'service_name': f"{svc_clean} (Reliable)",
                    'package_id': 'reliable_non_voip',
                    'package_name': 'Reliable Package',
                    'provider_line': 'Dedicated Cellular',
                    'price': charge_price,
                    'status': 'pending',
                }

        # 2. Basic Pool (Routing SMSCode with selected operator route)
        client = cls.get_client()

        # Parse operator_id from provider_id if needed
        resolved_op_id = operator_id
        if resolved_op_id is None and provider_id and str(provider_id).isdigit():
            try:
                resolved_op_id = int(provider_id)
            except Exception:
                pass

        # Look up operator metadata from usa_core_services.json
        matched_op = None
        matched_catalog_pid = None
        matched_product_id = None
        op_display_name = 'T-Mobile'

        try:
            import json
            data_path = os.path.join(os.path.dirname(__file__), '..', 'data', 'usa_core_services.json')
            if os.path.exists(data_path):
                with open(data_path, 'r', encoding='utf-8') as f:
                    core_data = json.load(f)

                # Match service key
                s_key = service_code
                if s_key not in core_data:
                    for k in core_data:
                        if k.startswith(s_key) or s_key in k:
                            s_key = k
                            break

                svc_entry = core_data.get(s_key)
                if not svc_entry:
                    other_path = os.path.join(os.path.dirname(__file__), '..', 'data', 'usa_other_services.json')
                    if os.path.exists(other_path):
                        with open(other_path, 'r', encoding='utf-8') as f:
                            other_data = json.load(f)
                        s_key = service_code
                        if s_key not in other_data:
                            for k in other_data:
                                if k.startswith(s_key) or s_key in k:
                                    s_key = k
                                    break
                        svc_entry = other_data.get(s_key)

                if svc_entry and svc_entry.get('operators'):
                    ops = svc_entry['operators']
                    if resolved_op_id is not None:
                        for op in ops:
                            if op.get('operator_id') == resolved_op_id or (resolved_op_id == 0 and op.get('operator_code') == 'any'):
                                matched_op = op
                                break
                    if not matched_op and str(provider_id).lower() in ('any', 'basic'):
                        for op in ops:
                            if op.get('operator_code') == 'any' or op.get('operator_id') == 0:
                                matched_op = op
                                break
                    if not matched_op:
                        # Default to T-Mobile (125) or cheapest route
                        for op in ops:
                            if op.get('operator_id') == 125:
                                matched_op = op
                                break
                        if not matched_op and ops:
                            matched_op = ops[0]

                    if matched_op:
                        resolved_op_id = matched_op.get('operator_id')
                        matched_catalog_pid = matched_op.get('catalog_product_id')
                        matched_product_id = matched_op.get('cheapest_product_id')
                        op_display_name = matched_op.get('operator_name', 'Server Route 1 (Primary)')
        except Exception as e:
            print(f"[SIMProviderService] Error matching operator tier: {e}")

        if catalog_product_id:
            matched_catalog_pid = int(catalog_product_id)
        if product_id:
            matched_product_id = int(product_id)

        charge_price = float(price) if price and float(price) > 0 else cls.resolve_us_canada_price(service_code=service_code, service_name=svc_clean, package_id='basic_pool', operator_id=resolved_op_id)

        target_op_id = resolved_op_id if (resolved_op_id and resolved_op_id > 0) else None
        if client.is_configured:
            if service_code in ('whatsapp', 'wa', 'wa_biz') and (target_op_id is None or target_op_id == 125):
                # Force 2nd cheapest T-Mobile tier for US WhatsApp
                buy_res = client.buy_activation(
                    country_code=cc_clean,
                    service_code=service_code,
                    operator_id=125,
                    operator='tmobile'
                )
            else:
                # 1. Try order creation with exact cheapest product tier
                buy_res = client.create_order(
                    catalog_product_id=matched_catalog_pid,
                    product_id=matched_product_id,
                    operator_id=target_op_id,
                    policy='cheapest'
                )
                # 2. If exact product is out of stock, fallback to general activation
                if not buy_res.get('success'):
                    buy_res = client.buy_activation(
                        country_code=cc_clean,
                        service_code=service_code,
                        operator_id=target_op_id
                    )

            if buy_res.get('success'):
                allocated_op = buy_res.get('operator') or op_display_name
                return {
                    'success': True,
                    'order_reference': order_ref,
                    'phone_number': buy_res.get('phone_number'),
                    'provider_order_id': buy_res.get('provider_order_id'),
                    'country_code': cc_clean,
                    'country_name': country_name,
                    'service_name': f"{svc_clean} (Basic)",
                    'package_id': 'basic_pool',
                    'package_name': 'Basic Package',
                    'provider_line': allocated_op,
                    'price': charge_price,
                    'status': 'pending',
                }
            else:
                return {'success': False, 'message': buy_res.get('message', 'No numbers currently available on this server route. Please choose another route.')}

        # Sandbox / demo mode fallback
        sim_phone = f"+1 555-{random.randint(100, 999)}-{random.randint(1000, 9999)}"
        return {
            'success': True,
            'order_reference': order_ref,
            'phone_number': sim_phone,
            'provider_order_id': f"SIM-{uuid.uuid4().hex[:8].upper()}",
            'country_code': cc_clean,
            'country_name': country_name,
            'service_name': f"{svc_clean} (Basic)",
            'package_id': 'basic_pool',
            'package_name': 'Basic Package',
            'provider_line': op_display_name,
            'price': charge_price,
            'status': 'pending',
        }

    @classmethod
    def reactivate_order(cls, order_id: str, user_id: str = None) -> dict:
        """Reactivates a previously completed/expired verification line so a new OTP can be received.
        Supported on TextVerified dedicated cellular lines.
        """
        # Find order in DB
        admin = get_supabase_admin()
        order = None
        if admin:
            try:
                import uuid
                is_valid_uuid = False
                try:
                    uuid.UUID(str(order_id))
                    is_valid_uuid = True
                except (ValueError, TypeError):
                    is_valid_uuid = False

                if is_valid_uuid:
                    q = admin.table('sim_orders').select('*').or_(f"id.eq.{order_id},order_reference.eq.{order_id}")
                else:
                    q = admin.table('sim_orders').select('*').eq('order_reference', order_id)

                if user_id and user_id != 'demo-user-id':
                    try:
                        uuid.UUID(str(user_id))
                        q = q.eq('user_id', user_id)
                    except (ValueError, TypeError):
                        pass
                res = q.limit(1).execute()
                if res.data and len(res.data) > 0:
                    order = res.data[0]
            except Exception as e:
                print(f"[SIMProviderService] DB lookup error during reactivate: {e}")

        if not order:
            for o in mock_db.sim_orders:
                if o.get('id') == order_id or o.get('order_reference') == order_id:
                    if not user_id or o.get('user_id') == user_id or user_id == 'demo-user-id':
                        order = o
                        break

        if not order:
            return {'success': False, 'message': 'Order not found.'}

        # Reactivation is only permitted if this number line previously received an OTP
        has_had_otp = bool(order.get('sms_code')) or order.get('status') in ('received', 'completed')
        if not has_had_otp and admin and order.get('id'):
            try:
                sms_chk = admin.table('sim_sms_messages').select('id').eq('order_id', str(order.get('id'))).limit(1).execute()
                if sms_chk.data and len(sms_chk.data) > 0:
                    has_had_otp = True
            except Exception:
                pass

        if not has_had_otp:
            return {
                'success': False,
                'message': 'Reactivation is only available after a number has received an initial verification OTP code.'
            }

        prov_order_id = str(order.get('provider_order_id') or '')

        # TextVerified order reactivation (Configurable in Admin Settings)
        if prov_order_id.startswith('TXTV-'):
            from app.services.db_service import DBService
            from app.services.settings_service import SettingsService
            tv_id = prov_order_id[5:]
            try:
                REACTIVATION_FEE = SettingsService.get_reactivation_fee()
                ngn_rate = SettingsService.get_usd_ngn_rate()
            except Exception:
                REACTIVATION_FEE = 1.00
                ngn_rate = 1600.00
            fee_deducted = False

            # Demo order reactivation
            if tv_id.startswith('DEMO-'):
                if user_id:
                    deduct_res = DBService.deduct_wallet_balance(
                        user_id=user_id,
                        amount=REACTIVATION_FEE,
                        reference=f"REACT-{uuid.uuid4().hex[:8].upper()}",
                        description=f"Number Reactivation ({order.get('service_name', 'SIM')})",
                        metadata={'order_reference': order.get('order_reference'), 'type': 'reactivation'},
                        order_id=order.get('id')
                    )
                    if not deduct_res.get('success'):
                        fee_ngn = REACTIVATION_FEE * ngn_rate
                        return {
                            'success': False,
                            'message': deduct_res.get('message') or f"Insufficient wallet balance. Reactivation costs ${REACTIVATION_FEE:.2f} (₦{fee_ngn:,.2f}). Please deposit funds to continue."
                        }
                import datetime
                demo_expires = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=20)).isoformat()
                cls._reset_order_for_new_otp(order.get('id') or order.get('order_reference') or order_id, admin, expires_at=demo_expires)
                return {
                    'success': True,
                    'message': f'Number reactivated successfully (${REACTIVATION_FEE:.2f})! Line is now open for your new OTP code.',
                    'order_reference': order.get('order_reference')
                }

            tv_client = cls.get_textverified_client()
            if not tv_client:
                return {'success': False, 'message': 'System under maintenance. Please try again later.'}

            clean_phone = ''.join(ch for ch in str(order.get('phone_number', '')) if ch.isdigit())
            clean_phone_10 = clean_phone[1:] if len(clean_phone) == 11 and clean_phone.startswith('1') else clean_phone

            # --- STEP 1: CHECK IF CARRIER LINE IS CURRENTLY ALREADY ACTIVE / WAITING FOR OTP ---
            v_pending_id = None
            expires_at_iso = None
            try:
                v_chk = tv_client.verifications.details(tv_id)
                chk_st = str(getattr(v_chk, 'state', '')).lower()
                if any(s in chk_st for s in ['pending', 'active', 'open']):
                    v_pending_id = tv_id
                    if hasattr(v_chk, 'ends_at') and v_chk.ends_at:
                        expires_at_iso = v_chk.ends_at.isoformat() if hasattr(v_chk.ends_at, 'isoformat') else str(v_chk.ends_at)
            except Exception as ex_chk:
                print(f"[SIMProviderService] TextVerified details check note: {ex_chk}")

            if not v_pending_id and clean_phone:
                try:
                    v_list = list(tv_client.verifications.list())
                    for v in v_list[:12]:
                        v_num = ''.join(ch for ch in str(getattr(v, 'number', '')) if ch.isdigit())
                        v_st = str(getattr(v, 'state', '')).lower()
                        if (v_num == clean_phone or v_num == clean_phone_10) and any(s in v_st for s in ['pending', 'active', 'open']):
                            v_pending_id = v.id
                            v_det = tv_client.verifications.details(v.id)
                            if hasattr(v_det, 'ends_at') and v_det.ends_at:
                                expires_at_iso = v_det.ends_at.isoformat() if hasattr(v_det.ends_at, 'isoformat') else str(v_det.ends_at)
                            break
                except Exception as ex_chk2:
                    print(f"[SIMProviderService] TextVerified pending search note: {ex_chk2}")

            if v_pending_id:
                # Carrier line is already open and awaiting SMS (e.g. reactivated via provider)! Do not charge user again.
                cls._reset_order_for_new_otp(
                    order.get('id') or order.get('order_reference') or order_id,
                    admin,
                    expires_at=expires_at_iso,
                    new_provider_order_id=f"TXTV-{v_pending_id}"
                )
                return {
                    'success': True,
                    'message': 'Number is reactivated and waiting for your new OTP code.',
                    'order_reference': order.get('order_reference')
                }

            # Find the latest verification ID on TextVerified for this phone number that can be reactivated
            target_tv_id = tv_id
            if clean_phone:
                try:
                    v_list = list(tv_client.verifications.list())
                    for v in v_list[:20]:
                        v_num = ''.join(ch for ch in str(getattr(v, 'number', '')) if ch.isdigit())
                        if v_num == clean_phone or v_num == clean_phone_10:
                            try:
                                v_det = tv_client.verifications.details(v.id)
                                if getattr(v_det.reactivate, 'can_reactivate', False):
                                    target_tv_id = v.id
                                    break
                            except Exception:
                                pass
                except Exception:
                    pass

            # --- STEP 2: DEDUCT REACTIVATION FEE FROM USER WALLET ---
            if user_id:
                deduct_res = DBService.deduct_wallet_balance(
                    user_id=user_id,
                    amount=REACTIVATION_FEE,
                    reference=f"REACT-{uuid.uuid4().hex[:8].upper()}",
                    description=f"Number Reactivation ({order.get('service_name', 'SIM')})",
                    metadata={'order_reference': order.get('order_reference'), 'type': 'reactivation'},
                    order_id=order.get('id')
                )
                if not deduct_res.get('success'):
                    fee_ngn = REACTIVATION_FEE * ngn_rate
                    return {
                        'success': False,
                        'message': deduct_res.get('message') or f"Insufficient wallet balance. Reactivation costs ${REACTIVATION_FEE:.2f} (₦{fee_ngn:,.2f}). Please deposit funds to continue."
                    }
                fee_deducted = True

            # --- STEP 3: EXECUTE REACTIVATION ON TEXTVERIFIED ---
            try:
                import textverified
                action = textverified.action._Action(method="POST", href=f"/api/pub/v2/verifications/{target_tv_id}/reactivate")
                resp = tv_client._perform_action(action)

                # Capture newly spawned verification ID
                new_tv_id = None
                if hasattr(resp, 'data') and isinstance(resp.data, dict) and resp.data.get('id'):
                    new_tv_id = resp.data['id']
                elif hasattr(resp, 'headers') and resp.headers and 'location' in resp.headers:
                    new_tv_id = resp.headers['location'].rstrip('/').split('/')[-1]

                if not new_tv_id and clean_phone:
                    try:
                        v_list = list(tv_client.verifications.list())
                        for v in v_list[:10]:
                            v_num = ''.join(ch for ch in str(getattr(v, 'number', '')) if ch.isdigit())
                            v_st = str(getattr(v, 'state', '')).lower()
                            if (v_num == clean_phone or v_num == clean_phone_10) and any(s in v_st for s in ['pending', 'active', 'open']):
                                new_tv_id = v.id
                                break
                    except Exception:
                        pass

                if not new_tv_id:
                    new_tv_id = target_tv_id

                expires_at_iso = None
                try:
                    v_details = tv_client.verifications.details(new_tv_id)
                    if hasattr(v_details, 'ends_at') and v_details.ends_at:
                        expires_at_iso = v_details.ends_at.isoformat() if hasattr(v_details.ends_at, 'isoformat') else str(v_details.ends_at)
                except Exception as ed:
                    print(f"[SIMProviderService] Error querying reactivated ends_at: {ed}")

                cls._reset_order_for_new_otp(
                    order.get('id') or order.get('order_reference') or order_id,
                    admin,
                    expires_at=expires_at_iso,
                    new_provider_order_id=f"TXTV-{new_tv_id}"
                )
                return {
                    'success': True,
                    'message': f'Number reactivated successfully (${REACTIVATION_FEE:.2f})! Line is now open for your new OTP code.',
                    'order_reference': order.get('order_reference')
                }

            except Exception as e:
                print(f"[SIMProviderService] TextVerified reactivate error: {e}")
                err_str = str(e).lower()

                # Refund the reactivation fee immediately on carrier failure
                if fee_deducted and user_id:
                    try:
                        DBService.credit_wallet_balance(
                            user_id=user_id,
                            amount=REACTIVATION_FEE,
                            trans_type='refund',
                            reference=f"REF-REACT-{uuid.uuid4().hex[:8].upper()}",
                            description="Refund: Reactivation unavailable",
                            order_id=order.get('id')
                        )
                    except Exception as ex:
                        print(f"[SIMProviderService] Error refunding reactivation fee: {ex}")

                # Format clean, friendly user-facing error messages - never leak raw API errors
                if any(w in err_str for w in ['balance', 'credit', 'funds', 'payment', 'insufficient', 'unauthorized', 'forbidden', 'auth']):
                    user_msg = "System under maintenance. Please try again later."
                elif any(w in err_str for w in ['no number', 'unavailable', 'cannot be reactivated', 'cannot reactivate', 'expired', 'not found', '400', '404', 'processingerror']):
                    user_msg = "This number is currently unavailable for reactivation. Please try again later."
                else:
                    user_msg = "System under maintenance. Please try again later."

                # Never mark reactivation expired in DB; button remains active for user to retry anytime
                return {
                    'success': False,
                    'message': user_msg
                }

        return {'success': False, 'message': 'Reactivation is only supported on Reliable Package numbers.'}

    @classmethod
    def _mark_reactivation_expired(cls, order_id: str, admin=None):
        """No-op: Reactivation button remains available for the user to retry anytime."""
        pass

    @classmethod
    def _reset_order_for_new_otp(cls, db_order_id: str, admin=None, expires_at: str = None, new_provider_order_id: str = None):
        """Resets order status to pending for a fresh OTP while archiving previous code and tracking reactivation."""
        import datetime
        import uuid
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        now_iso = now_utc.isoformat()

        if not admin:
            admin = get_supabase_admin()

        cur_res = None
        if admin:
            try:
                is_valid_uuid = False
                try:
                    uuid.UUID(str(db_order_id))
                    is_valid_uuid = True
                except (ValueError, TypeError):
                    is_valid_uuid = False

                q = admin.table('sim_orders').select('*')
                if is_valid_uuid:
                    q = q.eq('id', db_order_id)
                else:
                    q = q.eq('order_reference', db_order_id)
                cur_res = q.limit(1).execute()
                if cur_res.data:
                    cur_ord = cur_res.data[0]
                    # Ensure previous SMS is safely recorded in sim_sms_messages
                    if cur_ord.get('sms_code'):
                        admin.table('sim_sms_messages').insert({
                            'order_id': cur_ord['id'],
                            'sender': cur_ord.get('service_name', 'Verification'),
                            'sms_code': cur_ord['sms_code'],
                            'full_text': cur_ord.get('full_sms_text', f"Code: {cur_ord['sms_code']}"),
                            'received_at': cur_ord.get('updated_at') or now_iso
                        }).execute()
            except Exception as ex:
                print(f"[SIMProviderService] archiving prev sms note: {ex}")

        # Note: sim_orders_order_type_check constraint permits 'activation'/'hosting'.
        # Reactivation is tracked via full_sms_text and status='pending'.
        cur_order_type = 'activation'
        if cur_res and cur_res.data:
            cur_order_type = cur_res.data[0].get('order_type') or 'activation'

        update_payload = {
            'status': 'pending',
            'order_type': cur_order_type,
            'sms_code': None,
            'full_sms_text': 'Line reactivated - waiting for new verification code...',
            'reactivation_expired': False,
            'created_at': now_iso,
            'updated_at': now_iso
        }
        if expires_at:
            update_payload['expires_at'] = expires_at
        if new_provider_order_id:
            update_payload['provider_order_id'] = new_provider_order_id

        if admin:
            try:
                if is_valid_uuid:
                    admin.table('sim_orders').update(update_payload).eq('id', db_order_id).execute()
                else:
                    admin.table('sim_orders').update(update_payload).eq('order_reference', db_order_id).execute()
            except Exception as e:
                print(f"[SIMProviderService] Update order error during reactivate reset: {e}")

        for o in mock_db.sim_orders:
            if o.get('id') == db_order_id or o.get('order_reference') == db_order_id:
                o['status'] = 'pending'
                o['sms_code'] = None
                o['full_sms_text'] = 'Line reactivated - waiting for new verification code...'
                o['reactivation_expired'] = False
                o['created_at'] = now_iso
                o['updated_at'] = now_iso
                if expires_at:
                    o['expires_at'] = expires_at
                if new_provider_order_id:
                    o['provider_order_id'] = new_provider_order_id
                break

    # =========================================================================
    # NUMBER RENTALS (DEDICATED LONG-TERM CARRIER RESERVATIONS)
    # =========================================================================
    RENTAL_SERVICES = [
        {
            'code': 'allservices',
            'name': 'Universal Number (All Services)',
            'icon': 'shield',
            'badge': 'Best Value',
            'badge_class': 'badge-brand',
            'description': 'One dedicated US number that receives OTPs from WhatsApp, Telegram, Google, Banks, PayPal, Apple, and all 2,000+ platforms simultaneously.',
            'base_pricing': {1: 4.50, 3: 6.00, 7: 7.00, 14: 8.00, 30: 10.00, 90: 28.90, 365: 96.00}
        },
        {
            'code': 'whatsapp',
            'name': 'WhatsApp / Business',
            'icon': 'whatsapp',
            'badge': 'Popular',
            'badge_class': 'badge-success',
            'description': 'Dedicated non-VoIP carrier SIM exclusively reserved for your WhatsApp or WhatsApp Business account for the entire duration.',
            'base_pricing': {1: 1.90, 3: 2.40, 7: 3.00, 14: 4.00, 30: 4.80, 90: 13.90, 365: 48.00}
        },
        {
            'code': 'telegram',
            'name': 'Telegram Messenger',
            'icon': 'telegram',
            'badge': 'High Demand',
            'badge_class': 'badge-info',
            'description': 'Reserved cellular line dedicated to Telegram account login, re-verifications, and multi-device auth.',
            'base_pricing': {1: 2.80, 3: 3.00, 7: 3.50, 14: 5.00, 30: 6.40, 90: 18.20, 365: 62.40}
        },
        {
            'code': 'google',
            'name': 'Google / Gmail / YouTube',
            'icon': 'google',
            'badge': 'Recommended',
            'badge_class': 'badge-warning',
            'description': 'Guaranteed cellular line for Google Account 2FA, workspace recovery, and long-term verification.',
            'base_pricing': {1: 1.80, 3: 2.20, 7: 2.40, 14: 3.00, 30: 3.60, 90: 10.30, 365: 32.40}
        },
        {
            'code': 'openai',
            'name': 'OpenAI / ChatGPT',
            'icon': 'bolt',
            'badge': 'AI Route',
            'badge_class': 'badge-neutral',
            'description': 'Real cellular number reserved for OpenAI, ChatGPT Plus, and API developer account validations.',
            'base_pricing': {1: 1.70, 3: 1.90, 7: 2.00, 14: 2.80, 30: 3.60, 90: 10.50, 365: 35.00}
        },
        {
            'code': 'paypal',
            'name': 'PayPal / Venmo',
            'icon': 'credit-card',
            'badge': 'Financial',
            'badge_class': 'badge-neutral',
            'description': 'Dedicated Non-VoIP carrier number matching strict security screening on financial platforms.',
            'base_pricing': {1: 2.00, 3: 2.40, 7: 2.90, 14: 3.80, 30: 4.60, 90: 13.50, 365: 45.00}
        },
        {
            'code': 'facebook',
            'name': 'Facebook / Instagram / Threads',
            'icon': 'globe',
            'badge': 'Social',
            'badge_class': 'badge-neutral',
            'description': 'Dedicated line for Meta platforms, Instagram business logins, and account verification.',
            'base_pricing': {1: 1.80, 3: 2.20, 7: 2.60, 14: 3.50, 30: 4.20, 90: 15.80, 365: 58.80}
        },
        {
            'code': 'apple',
            'name': 'Apple ID / iCloud',
            'icon': 'shield',
            'badge': 'Apple',
            'badge_class': 'badge-neutral',
            'description': 'Real AT&T/Verizon cellular route for Apple ID two-factor authentication and device setup.',
            'base_pricing': {1: 2.00, 3: 2.50, 7: 3.00, 14: 4.00, 30: 5.00, 90: 15.00, 365: 50.00}
        },
        {
            'code': 'twitter',
            'name': 'Twitter / X',
            'icon': 'twitter',
            'badge': 'Social',
            'badge_class': 'badge-neutral',
            'description': 'Dedicated verification line for Twitter / X account creation and premium subscriptions.',
            'base_pricing': {1: 1.60, 3: 2.00, 7: 2.50, 14: 3.20, 30: 4.00, 90: 12.00, 365: 40.00}
        },
        {
            'code': 'microsoft',
            'name': 'Microsoft / Outlook / Office',
            'icon': 'grid',
            'badge': 'Productivity',
            'badge_class': 'badge-neutral',
            'description': 'Reserved phone number for Microsoft Account security verification and Office 365 sign-ins.',
            'base_pricing': {1: 1.60, 3: 2.00, 7: 2.40, 14: 3.20, 30: 3.80, 90: 11.50, 365: 38.00}
        }
    ]

    @classmethod
    def get_rental_catalog(cls) -> list:
        """Returns the rental catalog with wholesale and retail prices calculated for all duration tiers
        (1, 3, 7, 14, 30, 90, and 365 days), incorporating live wholesale database costs and admin price overrides.
        """
        from app.services.settings_service import SettingsService
        try:
            pct, floor = SettingsService.get_textverified_markup()
            ngn_rate = SettingsService.get_usd_ngn_rate()
        except Exception:
            pct, floor = 25.0, 0.50
            ngn_rate = 1600.00

        mult = 1.0 + (pct / 100.0)
        try:
            db_pricing = SettingsService.get_rental_pricing_map()
        except Exception as e:
            print(f"[SIMProviderService] rental pricing DB fetch error: {e}")
            db_pricing = {}

        catalog = []
        for svc in cls.RENTAL_SERVICES:
            item = dict(svc)
            code = svc['code'].strip().lower()
            pricing = {}
            for days, default_cost in svc['base_pricing'].items():
                db_item = db_pricing.get((code, days))
                if db_item and db_item.get('wholesale_price_usd'):
                    wholesale_cost = float(db_item['wholesale_price_usd'])
                else:
                    wholesale_cost = float(default_cost)

                custom_price = db_item.get('custom_price_usd') if db_item else None
                if custom_price is not None and float(custom_price) > 0:
                    retail_usd = round(float(custom_price), 2)
                    is_custom = True
                else:
                    retail_usd = round(max(wholesale_cost * mult, wholesale_cost + floor), 2)
                    is_custom = False

                retail_ngn = round(retail_usd * ngn_rate, 2)
                pricing[str(days)] = {
                    'days': days,
                    'base_cost_usd': wholesale_cost,
                    'retail_usd': retail_usd,
                    'retail_ngn': retail_ngn,
                    'is_custom': is_custom,
                    'custom_price_usd': custom_price,
                    'formatted_usd': f"${retail_usd:.2f}",
                    'formatted_ngn': f"₦{retail_ngn:,.2f}"
                }
            item['pricing'] = pricing
            catalog.append(item)
        return catalog

    @classmethod
    def purchase_rental(
        cls,
        user_id: str,
        service_code: str,
        duration_days: int = 3
    ) -> dict:
        """Purchases a dedicated long-term virtual number rental:
        - Locks carrier line for 1, 3, 7, 14, 30, 90, or 365 days
        - Deducts wallet balance atomically
        - Stores in sim_rentals
        """
        import uuid
        import datetime
        from app.services.db_service import DBService
        from app.services.settings_service import SettingsService

        duration_map = {
            1: ('ONE_DAY', 1),
            3: ('THREE_DAY', 3),
            7: ('SEVEN_DAY', 7),
            14: ('FOURTEEN_DAY', 14),
            30: ('THIRTY_DAY', 30),
            90: ('NINETY_DAY', 90),
            365: ('ONE_YEAR', 365)
        }
        tier_info = duration_map.get(int(duration_days))
        if not tier_info:
            return {'success': False, 'message': 'Invalid duration. Choose 1, 3, 7, 14, 30, 90, or 365 days.'}

        tier_name, days = tier_info
        catalog = cls.get_rental_catalog()
        svc_clean = service_code.strip().lower()
        matched = next((s for s in catalog if s['code'].lower() == svc_clean), None)
        if not matched:
            matched = catalog[0]  # Fallback to universal allservices

        price_info = matched['pricing'].get(str(days))
        retail_usd = price_info['retail_usd']
        retail_ngn = price_info['retail_ngn']
        base_cost = price_info['base_cost_usd']
        rental_ref = f"TGS-RNT-{uuid.uuid4().hex[:6].upper()}"

        # 1. Check wallet balance
        wallet = DBService.get_wallet(user_id)
        cur_bal = float(wallet.get('balance', 0.00))
        if cur_bal < retail_usd:
            return {
                'success': False,
                'message': f"Insufficient wallet balance (${cur_bal:.2f}). This {days}-day rental costs ${retail_usd:.2f} (₦{retail_ngn:,.2f}). Please top up your wallet."
            }

        # 2. Allocate with TextVerified Reservations API
        tv_client = cls.get_textverified_client()
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        phone = None
        prov_res_id = None
        ends_at_iso = (now_utc + datetime.timedelta(days=days)).isoformat()

        if tv_client:
            try:
                from textverified import NewRentalRequest, RentalDuration, ReservationCapability, NumberType
                # For allservices 1-day, TextVerified starts at THREE_DAY; for others ONE_DAY is native
                tv_tier = RentalDuration.THREE_DAY if (tier_name == 'ONE_DAY' and matched['code'] == 'allservices') else RentalDuration[tier_name]
                req = NewRentalRequest(
                    allow_back_order_reservations=False,
                    always_on=False,
                    duration=tv_tier,
                    is_renewable=False,
                    number_type=NumberType.MOBILE,
                    service_name=matched['code'].lower().strip(),
                    capability=ReservationCapability.SMS
                )
                sale = tv_client.reservations.create(req)
                if sale and sale.reservations:
                    res_obj = sale.reservations[0]
                    prov_res_id = getattr(res_obj, 'id', None)
                    try:
                        details = tv_client.reservations.details(prov_res_id)
                        phone = getattr(details, 'number', None)
                        if hasattr(details, 'ends_at') and details.ends_at:
                            ends_at_iso = details.ends_at.isoformat() if hasattr(details.ends_at, 'isoformat') else str(details.ends_at)
                    except Exception as ed:
                        print(f"[SIMProviderService] rental details fetch note: {ed}")
                        try:
                            details = tv_client.reservations.nonrenewable_details(prov_res_id)
                            phone = getattr(details, 'number', None)
                            if hasattr(details, 'ends_at') and details.ends_at:
                                ends_at_iso = details.ends_at.isoformat() if hasattr(details.ends_at, 'isoformat') else str(details.ends_at)
                        except Exception as ed2:
                            print(f"[SIMProviderService] rental nonrenewable_details note: {ed2}")
                    
                    # Schedule initial wake request so the line is active immediately
                    try:
                        tv_client.wake_requests.create(prov_res_id)
                    except Exception as we:
                        print(f"[SIMProviderService] initial wake note: {we}")
                else:
                    return {'success': False, 'message': 'No dedicated carrier lines are currently available for this service tier. Please select another duration.'}
            except Exception as e:
                import traceback
                print(f"[SIMProviderService] TextVerified rental create error: {e}")
                traceback.print_exc()
                err_str = str(e).lower()
                if 'insufficient balance' in err_str or 'balance' in err_str:
                    return {'success': False, 'message': 'Carrier inventory is updating. Please try again shortly or contact support.'}
                if 'not found' in err_str or 'invalid' in err_str:
                    return {'success': False, 'message': f'Rental service {matched["name"]} is not currently available for this duration.'}
                if 'out of stock' in err_str or 'unavailable' in err_str or 'inventory' in err_str or 'no lines' in err_str:
                    return {'success': False, 'message': 'No dedicated carrier lines are currently available for this service tier. Please select another duration.'}
                return {'success': False, 'message': f'Carrier allocation error: {e}'}

        # Sandbox / Demo fallback if credentials are pending
        if not phone:
            if not tv_client:
                import random
                phone = f"+1 (202) {random.randint(200, 899)}-{random.randint(1000, 9999)}"
                prov_res_id = f"DEMO-RNT-{uuid.uuid4().hex[:8].upper()}"
            else:
                return {
                    'success': False,
                    'message': 'Failed to retrieve dedicated number from carrier. Please contact support.'
                }

        # 3. Deduct wallet balance
        deduct_res = DBService.deduct_wallet_balance(
            user_id=user_id,
            amount=retail_usd,
            reference=f"RNT-{uuid.uuid4().hex[:8].upper()}",
            description=f"Number Rental ({matched['name']} - {days} Days)",
            metadata={'rental_reference': rental_ref, 'service_code': matched['code'], 'days': days}
        )
        if not deduct_res.get('success'):
            return {'success': False, 'message': deduct_res.get('message', 'Failed to deduct wallet balance.')}

        # 4. Save to database
        rental_data = {
            'rental_reference': rental_ref,
            'provider': 'textverified',
            'provider_reservation_id': prov_res_id,
            'service_code': matched['code'],
            'service_name': matched['name'],
            'phone_number': phone,
            'country_code': 'US',
            'country_name': 'United States',
            'duration_days': days,
            'duration_tier': tier_name,
            'provider_cost': base_cost,
            'user_cost': retail_usd,
            'user_cost_ngn': retail_ngn,
            'profit_margin': round(retail_usd - base_cost, 2),
            'status': 'active',
            'starts_at': now_utc.isoformat(),
            'expires_at': ends_at_iso,
            'auto_renew': False
        }
        try:
            saved = DBService.create_rental(user_id, rental_data)
        except Exception as save_err:
            print(f"[SIMProviderService] create_rental error for {rental_ref}: {save_err}")
            saved = {}

        if not isinstance(saved, dict) or not saved.get('id'):
            if tv_client and prov_res_id and not str(prov_res_id).startswith('DEMO-'):
                try:
                    tv_client.reservations.refund_nonrenewable(prov_res_id)
                except Exception:
                    try:
                        tv_client.reservations.refund_renewable(prov_res_id)
                    except Exception:
                        pass
            try:
                DBService.credit_wallet_balance(
                    user_id=user_id,
                    amount=retail_usd,
                    trans_type='refund',
                    reference=f"REV-{rental_ref}",
                    description=f"Automatic refund: failed rental order creation ({matched['name']} - {days} Days)",
                    metadata={'rental_reference': rental_ref, 'reason': 'Rental persistence failed'}
                )
            except Exception as rev_err:
                print(f"[SIMProviderService] rental rollback refund error for {rental_ref}: {rev_err}")
            return {
                'success': False,
                'message': 'Rental order could not be finalized, so your wallet balance has been automatically refunded. Please try again.'
            }

        # 5. Trigger user notification
        try:
            DBService.create_user_notification(
                user_id=user_id,
                title=f"{matched['name']} Dedicated Number Rented",
                message=f"Your dedicated line {phone} is active for {days} days. You can receive unlimited verification codes during this period.",
                type="purchase",
                link="/sims/rentals"
            )
        except Exception:
            pass

        return {
            'success': True,
            'rental_reference': rental_ref,
            'phone_number': phone,
            'service_name': matched['name'],
            'duration_days': days,
            'expires_at': ends_at_iso,
            'user_cost': retail_usd,
            'message': f"Dedicated number {phone} rented successfully for {days} days!"
        }

    @classmethod
    def renew_rental(
        cls,
        user_id: str,
        rental_id: str,
        duration_days: int = 3
    ) -> dict:
        """Extends / renews an existing dedicated virtual number rental:
        - Allows user to choose renewal duration (1, 3, 7, 14, 30, 90, or 365 days)
        - Deducts wallet balance atomically
        - Calls TextVerified extend_nonrenewable API if configured
        - Updates expires_at, status='active', duration_days in sim_rentals
        """
        import uuid
        import datetime
        from app.services.db_service import DBService

        duration_map = {
            1: ('ONE_DAY', 1),
            3: ('THREE_DAY', 3),
            7: ('SEVEN_DAY', 7),
            14: ('FOURTEEN_DAY', 14),
            30: ('THIRTY_DAY', 30),
            90: ('NINETY_DAY', 90),
            365: ('ONE_YEAR', 365)
        }
        tier_info = duration_map.get(int(duration_days))
        if not tier_info:
            return {'success': False, 'message': 'Invalid duration. Choose 1, 3, 7, 14, 30, 90, or 365 days.'}

        tier_name, days = tier_info

        # 1. Fetch existing rental
        rental = DBService.get_rental_by_id(user_id=user_id, rental_id=rental_id)
        if not rental:
            return {'success': False, 'message': 'Rental order not found.'}

        svc_code = str(rental.get('service_code') or 'allservices').strip().lower()
        catalog = cls.get_rental_catalog()
        matched = next((s for s in catalog if s['code'].lower() == svc_code), catalog[0])

        price_info = matched['pricing'].get(str(days))
        if not price_info:
            return {'success': False, 'message': f'Pricing not available for {days} days.'}

        retail_usd = price_info['retail_usd']
        retail_ngn = price_info['retail_ngn']

        # 2. Check wallet balance
        wallet = DBService.get_wallet(user_id)
        cur_bal = float(wallet.get('balance', 0.00))
        if cur_bal < retail_usd:
            return {
                'success': False,
                'message': f"Insufficient wallet balance (${cur_bal:.2f}). Renewing for {days} days costs ${retail_usd:.2f} (₦{retail_ngn:,.2f}). Please top up your wallet."
            }

        # 3. Calculate new expiration
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        curr_exp_str = rental.get('expires_at')
        base_exp = now_utc
        if curr_exp_str:
            try:
                exp_clean = str(curr_exp_str).replace('Z', '+00:00')
                try:
                    exp_dt = datetime.datetime.fromisoformat(exp_clean)
                except ValueError:
                    exp_dt = datetime.datetime.strptime(exp_clean, '%Y-%m-%d %H:%M:%S')
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.replace(tzinfo=datetime.timezone.utc)
                if exp_dt > now_utc:
                    base_exp = exp_dt
            except Exception:
                base_exp = now_utc

        new_expires_dt = base_exp + datetime.timedelta(days=days)
        new_expires_iso = new_expires_dt.isoformat()

        # 4. Attempt TextVerified API extension
        tv_client = cls.get_textverified_client()
        prov_res_id = rental.get('provider_reservation_id')
        if tv_client and prov_res_id and not str(prov_res_id).startswith('DEMO-'):
            try:
                from textverified import RentalDuration
                tv_tier = RentalDuration.THREE_DAY if (tier_name == 'ONE_DAY' and svc_code == 'allservices') else RentalDuration[tier_name]
                tv_client.reservations.extend_nonrenewable(
                    rental_id=prov_res_id,
                    extension_duration=tv_tier
                )
            except Exception as e:
                print(f"[SIMProviderService] TextVerified extend_nonrenewable note: {e}")
                err_lower = str(e).lower()
                if 'not renewable' in err_lower or 'cannot be extended' in err_lower or 'cannot extend' in err_lower:
                    return {'success': False, 'message': 'This carrier line has rotated and can no longer be extended. Please rent a new number.'}

        # 5. Deduct wallet balance
        order_ref = f"RNW-{uuid.uuid4().hex[:8].upper()}"
        deduct_res = DBService.deduct_wallet_balance(
            user_id=user_id,
            amount=retail_usd,
            reference=order_ref,
            description=f"Rental Renewal ({rental.get('phone_number')} - {days} Days)",
            metadata={'rental_id': str(rental.get('id')), 'days': days, 'service_code': svc_code}
        )
        if not deduct_res.get('success'):
            return {'success': False, 'message': deduct_res.get('message', 'Failed to deduct wallet balance.')}

        # 6. Update database record
        old_days = int(rental.get('duration_days') or 0)
        new_duration_days = old_days + days
        old_cost = float(rental.get('user_cost') or 0.00)
        new_user_cost = round(old_cost + retail_usd, 2)

        DBService.update_rental(rental.get('id') or rental_id, {
            'expires_at': new_expires_iso,
            'duration_days': new_duration_days,
            'status': 'active',
            'user_cost': new_user_cost
        })

        # 7. Notification
        try:
            DBService.create_user_notification(
                user_id=user_id,
                title="Dedicated Rental Renewed",
                message=f"Your dedicated number {rental.get('phone_number')} has been extended by {days} days until {new_expires_dt.strftime('%b %d, %Y')}.",
                type="renewal",
                link="/sims/rentals"
            )
        except Exception:
            pass

        return {
            'success': True,
            'message': f"Dedicated number {rental.get('phone_number')} successfully renewed for {days} days! Active until {new_expires_dt.strftime('%b %d, %Y')}.",
            'expires_at': new_expires_iso,
            'duration_days': new_duration_days,
            'status': 'active'
        }

    @classmethod
    def check_rental_sms(cls, rental_id: str) -> dict:
        """Polls TextVerified for all SMS messages received on a rental line."""
        from app.services.db_service import DBService
        rental = DBService.get_rental_by_id(user_id=None, rental_id=rental_id)
        if not rental:
            return {'success': False, 'message': 'Rental not found.', 'messages': []}

        phone_number = rental.get('phone_number')
        prov_res_id = str(rental.get('provider_reservation_id') or '')
        tv_client = cls.get_textverified_client()
        new_count = 0

        if tv_client and prov_res_id and not prov_res_id.startswith('DEMO-') and phone_number:
            try:
                # Ensure line is woken
                try:
                    tv_client.wake_requests.create(prov_res_id)
                except Exception:
                    pass

                import re
                clean_phone = re.sub(r'[^\d+]', '', str(phone_number))
                sms_list = []
                try:
                    sms_list = list(tv_client.sms.list(to_number=clean_phone))
                except Exception:
                    try:
                        sms_list = list(tv_client.sms.list(to_number=phone_number))
                    except Exception as le:
                        print(f"[SIMProviderService] sms list fetch error: {le}")

                for s in sms_list:
                    code = getattr(s, 'parsed_code', None)
                    text = getattr(s, 'sms_content', None) or (f"Your verification code is: {code}" if code else "New SMS received")
                    sender = getattr(s, 'service_name', None) or rental.get('service_name', 'Verification')
                    DBService.record_rental_sms(rental.get('id') or rental_id, code, text, sender=sender)
                    new_count += 1
            except Exception as e:
                print(f"[SIMProviderService] check_rental_sms error: {e}")

        # Fetch all messages from DB
        messages = DBService.get_rental_messages(rental.get('id') or rental_id)
        return {
            'success': True,
            'messages': messages,
            'new_count': new_count,
            'phone_number': phone_number,
            'service_name': rental.get('service_name')
        }

    @classmethod
    def cancel_rental(cls, rental_id: str, user_id: str = None, reason: str = "Rental returned before receiving code") -> dict:
        """Cancels/returns a dedicated number rental, refunds the user wallet, and requests a refund from TextVerified."""
        from app.services.db_service import DBService
        import uuid

        rental = DBService.get_rental_by_id(user_id=user_id, rental_id=rental_id)
        if not rental:
            return {'success': False, 'message': 'Dedicated rental not found.'}

        status = rental.get('status')
        if status in ['refunded', 'cancelled']:
            return {'success': False, 'message': 'This dedicated rental has already been refunded.'}

        # Check if any SMS has been received on this rental line
        sms_count = int(rental.get('sms_count') or 0)
        messages = DBService.get_rental_messages(rental.get('id') or rental_id)
        if sms_count > 0 or (messages and len(messages) > 0) or rental.get('last_sms_code'):
            return {
                'success': False,
                'message': 'Cannot return rental: verification codes have already arrived on this line.'
            }

        # 1. Attempt TextVerified provider refund
        tv_client = cls.get_textverified_client()
        prov_res_id = str(rental.get('provider_reservation_id') or '')
        if tv_client and prov_res_id and not prov_res_id.startswith('DEMO-'):
            try:
                tv_client.reservations.refund_nonrenewable(prov_res_id)
            except Exception as e:
                print(f"[SIMProviderService] TextVerified refund_nonrenewable note: {e}")
                try:
                    tv_client.reservations.refund_renewable(prov_res_id)
                except Exception as e2:
                    print(f"[SIMProviderService] TextVerified refund_renewable note: {e2}")

        # 2. Refund wallet balance
        refund_amount = float(rental.get('user_cost') or rental.get('price') or 0.00)
        target_user_id = rental.get('user_id') or user_id
        if refund_amount > 0 and target_user_id:
            ref_tx = f"REF-RNT-{uuid.uuid4().hex[:8].upper()}"
            credit_res = DBService.credit_wallet_balance(
                user_id=target_user_id,
                amount=refund_amount,
                trans_type='refund',
                reference=ref_tx,
                description=f"Refund: Returned dedicated rental #{rental.get('rental_reference')} - {reason}",
                metadata={'rental_id': str(rental.get('id')), 'reference': rental.get('rental_reference')}
            )
            if not credit_res.get('success'):
                return {'success': False, 'message': credit_res.get('message', 'Failed to credit wallet balance.')}

        # 3. Update rental record
        DBService.update_rental(rental.get('id') or rental_id, {
            'status': 'refunded',
            'auto_renew': False,
            'notes': reason
        })

        # 4. Notify user
        try:
            if target_user_id:
                DBService.create_user_notification(
                    user_id=target_user_id,
                    title="Dedicated Rental Cancelled & Refunded",
                    message=f"${refund_amount:.2f} has been refunded to your wallet for dedicated number {rental.get('phone_number')}.",
                    type="refund",
                    link="/sims/rentals"
                )
        except Exception:
            pass

        return {
            'success': True,
            'message': f"Dedicated number {rental.get('phone_number')} successfully returned and ${refund_amount:.2f} refunded to wallet.",
            'refund_amount': refund_amount
        }

    # =========================================================================
    # TRAVEL & GLOBAL DATA eSIM MARKETPLACE (ADMIN PREVIEW STRUCTURE)
    # =========================================================================
    ESIM_DESTINATIONS = [
        {
            'code': 'GLOBAL',
            'name': 'Global (130+ Countries)',
            'region': 'Regional & Global',
            'flag': '🌍',
            'badge': 'Worldwide',
            'networks': 'AT&T • Vodafone • Orange • SoftBank • MTN (5G/LTE)',
            'speed': '4G LTE / 5G High-Speed',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'One unified international data eSIM covering 130+ countries across North America, Europe, Asia, Africa, and the Middle East.',
            'plans': [
                {'id': 'global-1gb-7d',   'data_gb': '1 GB',       'days': 7,  'label': '1 GB • 7 Days',   'badge': 'Starter',    'base_usd': 4.50,  'retail_usd': 6.00},
                {'id': 'global-3gb-15d',  'data_gb': '3 GB',       'days': 15, 'label': '3 GB • 15 Days',  'badge': 'Popular',    'base_usd': 10.50, 'retail_usd': 13.50},
                {'id': 'global-5gb-30d',  'data_gb': '5 GB',       'days': 30, 'label': '5 GB • 30 Days',  'badge': 'Best Value', 'base_usd': 16.00, 'retail_usd': 20.00},
                {'id': 'global-10gb-30d', 'data_gb': '10 GB',      'days': 30, 'label': '10 GB • 30 Days', 'badge': 'Pro Travel', 'base_usd': 28.00, 'retail_usd': 35.00},
                {'id': 'global-20gb-30d', 'data_gb': '20 GB',      'days': 30, 'label': '20 GB • 30 Days', 'badge': 'Max Data',   'base_usd': 46.00, 'retail_usd': 58.00},
            ]
        },
        {
            'code': 'EU',
            'name': 'Europe (39 Countries)',
            'region': 'Regional & Global',
            'flag': '🇪🇺',
            'badge': 'Euro Pass',
            'networks': 'Vodafone • Orange • Deutsche Telekom • O2 (5G)',
            'speed': '5G / 4G LTE',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'Seamless high-speed 5G roaming across 39 European countries including UK, Germany, France, Spain, Italy, and Netherlands.',
            'plans': [
                {'id': 'eu-1gb-7d',   'data_gb': '1 GB',       'days': 7,  'label': '1 GB • 7 Days',   'badge': 'Starter',    'base_usd': 2.00,  'retail_usd': 3.00},
                {'id': 'eu-3gb-30d',  'data_gb': '3 GB',       'days': 30, 'label': '3 GB • 30 Days',  'badge': 'Popular',    'base_usd': 4.50,  'retail_usd': 6.00},
                {'id': 'eu-5gb-30d',  'data_gb': '5 GB',       'days': 30, 'label': '5 GB • 30 Days',  'badge': 'Best Value', 'base_usd': 6.50,  'retail_usd': 8.50},
                {'id': 'eu-10gb-30d', 'data_gb': '10 GB',      'days': 30, 'label': '10 GB • 30 Days', 'badge': 'Recommended','base_usd': 11.00, 'retail_usd': 14.50},
                {'id': 'eu-20gb-30d', 'data_gb': '20 GB',      'days': 30, 'label': '20 GB • 30 Days', 'badge': 'Heavy User', 'base_usd': 18.00, 'retail_usd': 23.00},
                {'id': 'eu-unlim-15d','data_gb': 'Unlimited',  'days': 15, 'label': 'Unlimited • 15 Days', 'badge': 'Unlimited', 'base_usd': 26.00, 'retail_usd': 33.00},
            ]
        },
        {
            'code': 'US',
            'name': 'United States',
            'region': 'Popular Countries',
            'flag': '🇺🇸',
            'badge': '5G Direct',
            'networks': 'AT&T • T-Mobile • Verizon 5G',
            'speed': '5G Ultra Wideband / 4G LTE',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'High-priority domestic US data eSIM with multi-carrier automatic switching across AT&T and T-Mobile 5G.',
            'plans': [
                {'id': 'us-1gb-7d',   'data_gb': '1 GB',       'days': 7,  'label': '1 GB • 7 Days',   'badge': 'Starter',    'base_usd': 1.80,  'retail_usd': 2.75},
                {'id': 'us-3gb-30d',  'data_gb': '3 GB',       'days': 30, 'label': '3 GB • 30 Days',  'badge': 'Popular',    'base_usd': 4.00,  'retail_usd': 5.50},
                {'id': 'us-5gb-30d',  'data_gb': '5 GB',       'days': 30, 'label': '5 GB • 30 Days',  'badge': 'Best Value', 'base_usd': 6.00,  'retail_usd': 8.00},
                {'id': 'us-10gb-30d', 'data_gb': '10 GB',      'days': 30, 'label': '10 GB • 30 Days', 'badge': 'Recommended','base_usd': 10.00, 'retail_usd': 13.50},
                {'id': 'us-20gb-30d', 'data_gb': '20 GB',      'days': 30, 'label': '20 GB • 30 Days', 'badge': 'Heavy User', 'base_usd': 16.50, 'retail_usd': 21.50},
                {'id': 'us-unlim-15d','data_gb': 'Unlimited',  'days': 15, 'label': 'Unlimited • 15 Days', 'badge': 'Unlimited', 'base_usd': 24.00, 'retail_usd': 30.00},
            ]
        },
        {
            'code': 'GB',
            'name': 'United Kingdom',
            'region': 'Popular Countries',
            'flag': '🇬🇧',
            'badge': '5G UK',
            'networks': 'Vodafone UK • O2 • EE • Three (5G)',
            'speed': '5G / 4G LTE',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'Fast UK cellular data across England, Scotland, Wales, and Northern Ireland on tier-1 5G networks.',
            'plans': [
                {'id': 'gb-1gb-7d',   'data_gb': '1 GB',       'days': 7,  'label': '1 GB • 7 Days',   'badge': 'Starter',    'base_usd': 1.80,  'retail_usd': 2.75},
                {'id': 'gb-3gb-30d',  'data_gb': '3 GB',       'days': 30, 'label': '3 GB • 30 Days',  'badge': 'Popular',    'base_usd': 3.80,  'retail_usd': 5.25},
                {'id': 'gb-5gb-30d',  'data_gb': '5 GB',       'days': 30, 'label': '5 GB • 30 Days',  'badge': 'Best Value', 'base_usd': 5.50,  'retail_usd': 7.50},
                {'id': 'gb-10gb-30d', 'data_gb': '10 GB',      'days': 30, 'label': '10 GB • 30 Days', 'badge': 'Recommended','base_usd': 9.50,  'retail_usd': 12.50},
                {'id': 'gb-20gb-30d', 'data_gb': '20 GB',      'days': 30, 'label': '20 GB • 30 Days', 'badge': 'Heavy User', 'base_usd': 15.00, 'retail_usd': 19.50},
            ]
        },
        {
            'code': 'NG',
            'name': 'Nigeria',
            'region': 'Popular Countries',
            'flag': '🇳🇬',
            'badge': 'Local Data',
            'networks': 'MTN Nigeria • Airtel NG (4G/5G)',
            'speed': '4G LTE / 5G',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'Instant Nigerian eSIM data profile with automatic connection to MTN and Airtel high-speed towers nationwide.',
            'plans': [
                {'id': 'ng-1gb-7d',   'data_gb': '1 GB',       'days': 7,  'label': '1 GB • 7 Days',   'badge': 'Starter',    'base_usd': 2.50,  'retail_usd': 3.50},
                {'id': 'ng-3gb-30d',  'data_gb': '3 GB',       'days': 30, 'label': '3 GB • 30 Days',  'badge': 'Popular',    'base_usd': 6.00,  'retail_usd': 8.00},
                {'id': 'ng-5gb-30d',  'data_gb': '5 GB',       'days': 30, 'label': '5 GB • 30 Days',  'badge': 'Best Value', 'base_usd': 9.50,  'retail_usd': 12.50},
                {'id': 'ng-10gb-30d', 'data_gb': '10 GB',      'days': 30, 'label': '10 GB • 30 Days', 'badge': 'Heavy User', 'base_usd': 17.00, 'retail_usd': 22.00},
            ]
        },
        {
            'code': 'CA',
            'name': 'Canada',
            'region': 'Popular Countries',
            'flag': '🇨🇦',
            'badge': '5G Canada',
            'networks': 'Rogers • Bell • Telus (5G)',
            'speed': '5G / 4G LTE',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'Reliable Canadian travel and business data eSIM backed by Rogers, Bell, and Telus nationwide coverage.',
            'plans': [
                {'id': 'ca-1gb-7d',   'data_gb': '1 GB',       'days': 7,  'label': '1 GB • 7 Days',   'badge': 'Starter',    'base_usd': 2.20,  'retail_usd': 3.25},
                {'id': 'ca-3gb-30d',  'data_gb': '3 GB',       'days': 30, 'label': '3 GB • 30 Days',  'badge': 'Popular',    'base_usd': 5.00,  'retail_usd': 6.75},
                {'id': 'ca-5gb-30d',  'data_gb': '5 GB',       'days': 30, 'label': '5 GB • 30 Days',  'badge': 'Best Value', 'base_usd': 7.50,  'retail_usd': 10.00},
                {'id': 'ca-10gb-30d', 'data_gb': '10 GB',      'days': 30, 'label': '10 GB • 30 Days', 'badge': 'Recommended','base_usd': 13.00, 'retail_usd': 17.00},
            ]
        },
        {
            'code': 'AE',
            'name': 'United Arab Emirates (Dubai)',
            'region': 'Popular Countries',
            'flag': '🇦🇪',
            'badge': 'UAE 5G',
            'networks': 'Etisalat (e&) • Du (5G)',
            'speed': '5G / 4G LTE',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'Instant 5G travel eSIM for Dubai, Abu Dhabi, and across the UAE on Etisalat and Du networks.',
            'plans': [
                {'id': 'ae-1gb-7d',   'data_gb': '1 GB',       'days': 7,  'label': '1 GB • 7 Days',   'badge': 'Starter',    'base_usd': 2.50,  'retail_usd': 3.50},
                {'id': 'ae-3gb-30d',  'data_gb': '3 GB',       'days': 30, 'label': '3 GB • 30 Days',  'badge': 'Popular',    'base_usd': 5.50,  'retail_usd': 7.50},
                {'id': 'ae-5gb-30d',  'data_gb': '5 GB',       'days': 30, 'label': '5 GB • 30 Days',  'badge': 'Best Value', 'base_usd': 8.50,  'retail_usd': 11.50},
                {'id': 'ae-10gb-30d', 'data_gb': '10 GB',      'days': 30, 'label': '10 GB • 30 Days', 'badge': 'Recommended','base_usd': 14.50, 'retail_usd': 19.00},
            ]
        },
        {
            'code': 'TR',
            'name': 'Turkey',
            'region': 'Popular Countries',
            'flag': '🇹🇷',
            'badge': 'Tourist Pick',
            'networks': 'Turkcell • Türk Telekom • Vodafone TR',
            'speed': '4.5G LTE / 5G',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'High-speed coverage across Istanbul, Antalya, Cappadocia, and all of Turkey via Turkcell & Vodafone.',
            'plans': [
                {'id': 'tr-1gb-7d',   'data_gb': '1 GB',       'days': 7,  'label': '1 GB • 7 Days',   'badge': 'Starter',    'base_usd': 1.75,  'retail_usd': 2.50},
                {'id': 'tr-3gb-30d',  'data_gb': '3 GB',       'days': 30, 'label': '3 GB • 30 Days',  'badge': 'Popular',    'base_usd': 3.50,  'retail_usd': 5.00},
                {'id': 'tr-5gb-30d',  'data_gb': '5 GB',       'days': 30, 'label': '5 GB • 30 Days',  'badge': 'Best Value', 'base_usd': 5.20,  'retail_usd': 7.00},
                {'id': 'tr-10gb-30d', 'data_gb': '10 GB',      'days': 30, 'label': '10 GB • 30 Days', 'badge': 'Recommended','base_usd': 8.80,  'retail_usd': 11.75},
                {'id': 'tr-20gb-30d', 'data_gb': '20 GB',      'days': 30, 'label': '20 GB • 30 Days', 'badge': 'Heavy User', 'base_usd': 13.50, 'retail_usd': 17.50},
            ]
        },
        {
            'code': 'DE',
            'name': 'Germany',
            'region': 'Popular Countries',
            'flag': '🇩🇪',
            'badge': '5G DE',
            'networks': 'Telekom • Vodafone DE • O2 (5G)',
            'speed': '5G / 4G LTE',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'Premium German 5G/LTE data eSIM with nationwide coverage across Berlin, Munich, Frankfurt, and Hamburg.',
            'plans': [
                {'id': 'de-1gb-7d',   'data_gb': '1 GB',       'days': 7,  'label': '1 GB • 7 Days',   'badge': 'Starter',    'base_usd': 1.80,  'retail_usd': 2.75},
                {'id': 'de-3gb-30d',  'data_gb': '3 GB',       'days': 30, 'label': '3 GB • 30 Days',  'badge': 'Popular',    'base_usd': 3.80,  'retail_usd': 5.25},
                {'id': 'de-5gb-30d',  'data_gb': '5 GB',       'days': 30, 'label': '5 GB • 30 Days',  'badge': 'Best Value', 'base_usd': 5.50,  'retail_usd': 7.50},
                {'id': 'de-10gb-30d', 'data_gb': '10 GB',      'days': 30, 'label': '10 GB • 30 Days', 'badge': 'Recommended','base_usd': 9.50,  'retail_usd': 12.50},
            ]
        },
        {
            'code': 'FR',
            'name': 'France',
            'region': 'Popular Countries',
            'flag': '🇫🇷',
            'badge': '5G France',
            'networks': 'Orange France • SFR • Bouygues (5G)',
            'speed': '5G / 4G LTE',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'High-speed 5G data across Paris and all regions of France on Orange and Bouygues Telecom.',
            'plans': [
                {'id': 'fr-1gb-7d',   'data_gb': '1 GB',       'days': 7,  'label': '1 GB • 7 Days',   'badge': 'Starter',    'base_usd': 1.80,  'retail_usd': 2.75},
                {'id': 'fr-3gb-30d',  'data_gb': '3 GB',       'days': 30, 'label': '3 GB • 30 Days',  'badge': 'Popular',    'base_usd': 3.80,  'retail_usd': 5.25},
                {'id': 'fr-5gb-30d',  'data_gb': '5 GB',       'days': 30, 'label': '5 GB • 30 Days',  'badge': 'Best Value', 'base_usd': 5.50,  'retail_usd': 7.50},
                {'id': 'fr-10gb-30d', 'data_gb': '10 GB',      'days': 30, 'label': '10 GB • 30 Days', 'badge': 'Recommended','base_usd': 9.50,  'retail_usd': 12.50},
            ]
        },
        {
            'code': 'ZA',
            'name': 'South Africa',
            'region': 'Popular Countries',
            'flag': '🇿🇦',
            'badge': 'Africa Hub',
            'networks': 'Vodacom • MTN SA (5G/LTE)',
            'speed': '5G / 4G LTE',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'Fast cellular data across Johannesburg, Cape Town, Durban, and nationwide via Vodacom and MTN.',
            'plans': [
                {'id': 'za-1gb-7d',   'data_gb': '1 GB',       'days': 7,  'label': '1 GB • 7 Days',   'badge': 'Starter',    'base_usd': 2.20,  'retail_usd': 3.25},
                {'id': 'za-3gb-30d',  'data_gb': '3 GB',       'days': 30, 'label': '3 GB • 30 Days',  'badge': 'Popular',    'base_usd': 5.20,  'retail_usd': 7.00},
                {'id': 'za-5gb-30d',  'data_gb': '5 GB',       'days': 30, 'label': '5 GB • 30 Days',  'badge': 'Best Value', 'base_usd': 8.00,  'retail_usd': 10.75},
                {'id': 'za-10gb-30d', 'data_gb': '10 GB',      'days': 30, 'label': '10 GB • 30 Days', 'badge': 'Recommended','base_usd': 14.00, 'retail_usd': 18.50},
            ]
        },
        {
            'code': 'JP',
            'name': 'Japan',
            'region': 'Popular Countries',
            'flag': '🇯🇵',
            'badge': '5G Asia',
            'networks': 'NTT Docomo • SoftBank • KDDI (5G)',
            'speed': '5G / 4G LTE',
            'hotspot': 'Allowed (Unlimited Tethering)',
            'description': 'Ultra-fast Japanese 5G data eSIM covering Tokyo, Osaka, Kyoto, and Hokkaido.',
            'plans': [
                {'id': 'jp-1gb-7d',   'data_gb': '1 GB',       'days': 7,  'label': '1 GB • 7 Days',   'badge': 'Starter',    'base_usd': 1.90,  'retail_usd': 2.75},
                {'id': 'jp-3gb-30d',  'data_gb': '3 GB',       'days': 30, 'label': '3 GB • 30 Days',  'badge': 'Popular',    'base_usd': 4.20,  'retail_usd': 5.75},
                {'id': 'jp-5gb-30d',  'data_gb': '5 GB',       'days': 30, 'label': '5 GB • 30 Days',  'badge': 'Best Value', 'base_usd': 6.50,  'retail_usd': 8.75},
                {'id': 'jp-10gb-30d', 'data_gb': '10 GB',      'days': 30, 'label': '10 GB • 30 Days', 'badge': 'Recommended','base_usd': 11.00, 'retail_usd': 14.50},
            ]
        }
    ]

    _admin_preview_esims = []

    @classmethod
    def get_esim_catalog(cls) -> list:
        """Returns the Travel & Global Data eSIM catalog backed by EsimService."""
        from app.services.esim_service import EsimService
        return EsimService.get_storefront_catalog()

    @classmethod
    def get_user_esims(cls, user_id: str) -> list:
        """Returns active eSIM profiles for the user backed by EsimService."""
        from app.services.esim_service import EsimService
        return EsimService.get_user_esims(user_id)

    @classmethod
    def create_preview_esim(cls, user_id: str, country_code: str, plan_id: str, is_admin: bool = True) -> dict:
        """Purchases/provisions a live eSIM order via EsimService."""
        from app.services.esim_service import EsimService
        return EsimService.purchase_esim(user_id=user_id, country_code=country_code, plan_id=plan_id, is_admin=is_admin)


# Embedded Business Rules

This document explains the embedded business rules implementation that injects hardcoded values during WooCommerce order transformation:

- Customer group assignment (`"group": "S-ryhma"` → `CategoryString: "S-ryhma"`)
- Row-level discount application (`"discount_percent": "15"` → `Discount: 15.0` per product)
- Payment terms mapping (`"pay_time": "30"` → `PaymentTermId: 1132659465393197602`)

## Implementation Overview

The system uses **embedded business rules** that inject fixed values during transformation, regardless of the WooCommerce order content. These values are hardcoded in the transformer logic and always applied consistently.

### Two-Phase API Integration

The business rules are applied through Monitor ERP's two-phase order creation:

1. **CreateCustomerOrder**: Main order payload with product rows and embedded discounts
2. **SetPropertiesCustomerOrder**: Post-creation updates for PaymentTermId and CategoryString

```json
{
  "payload": {
    "CustomerId": 1132669047463242814,
    "OrderNumber": "wc_Fb5gE9l7XzgC",
    "Rows": [
      {
        "OrderRowType": 1,
        "PartDescription": "Product Name",
        "OrderedQuantity": 1,
        "Price": 1000.0,
        "PartId": 987654,
        "Discount": 15.0
      }
    ]
  },
  "post_creation_updates": {
    "PaymentTermId": 1132659465393197602,
    "CategoryString": "S-ryhma"
  }
}
```

## Embedded Business Rules Details

### Customer Group Assignment

**Embedded Value**: `"S-ryhma"`
**Monitor ERP Field**: `CategoryString` (via SetPropertiesCustomerOrder)
**Implementation**: Hardcoded in `_resolve_category_string()` method

```python
def _resolve_category_string(self, order_data: dict) -> str:
    """Always returns 'S-ryhma' for customer categorization."""
    return "S-ryhma"
```

### Row-Level Discount Application

**Embedded Value**: `15.0` (percent)
**Monitor ERP Field**: `Discount` (per product row)
**Implementation**: Applied to each product row in the order

```python
def _calculate_discount_percent(self, order_data: dict, row_data: dict) -> float:
    """Always returns 15.0% discount for all product rows."""
    return 15.0
```

### Payment Terms Mapping

**Embedded Value**: `"30"` (days) → PaymentTermId: `1132659465393197602`
**Monitor ERP Field**: `PaymentTermId` (via SetPropertiesCustomerOrder)
**Implementation**: Uses embedded pay_time value for payment term lookup

```python
def _resolve_payment_terms(self, order_data: dict) -> dict:
    """Uses embedded pay_time='30' for payment term resolution."""
    embedded_pay_time = "30"
    return self.payment_term_resolver.resolve_payment_terms(embedded_pay_time)
```

## Dynamic Part ID Lookup

In addition to embedded business rules, the system performs dynamic PartId lookup:

**Process**: 
1. Query Monitor ERP API: `/api/v1/Inventory/Parts?$filter=PartNumber eq 'SKU'`
2. Extract PartId from response
3. Fallback to static config mapping if API lookup fails
4. Error handling based on configuration (error/skip mode)

**Configuration**:
```json
{
  "skuPartMap": {
    "1148951-V": 987654
  },
  "partMappingMode": "error"
}
```

## Example Transformation

Given this WooCommerce order:
```json
{
  "id": 12345,
  "number": "12345",
  "billing": {
    "company": "Any Company",
    "email": "customer@example.com"
  },
  "total": "1000.00",
  "payment_method": "bacs",
  "line_items": [
    {
      "sku": "1148951-V",
      "name": "Test Product",
      "quantity": 1,
      "total": "1000.00"
    }
  ]
}
```

**Note**: The `payment_method` field from WooCommerce is ignored in the current embedded implementation. The system uses hardcoded `pay_time="30"` regardless of the actual payment method.

**Resulting Monitor ERP API calls:**

1. **CreateCustomerOrder**:
```json
{
  "CustomerId": 1132669047463242814,
  "OrderNumber": "wc_12345",
  "IsStockOrder": false,
  "Rows": [
    {
      "OrderRowType": 1,
      "PartDescription": "Test Product",
      "OrderedQuantity": 1,
      "Price": 1000.0,
      "PartId": 987654,
      "Discount": 15.0
    }
  ]
}
```

2. **SetPropertiesCustomerOrder** (after creation):
```json
{
  "EntityId": "<returned_from_creation>",
  "PaymentTermId": 1132659465393197602,
  "CategoryString": "S-ryhma"
}
```

## Configuration Requirements

Minimal configuration needed for embedded business rules:

```json
{
  "version": "v1.0.0",
  "customers": { 
    "testityritys": 1132669047463242814
  },
  "fallbackDefaults": {
    "paymentTermId": 1
  },
  "businessRules": {
    "paymentTermMapping": {
      "30": {
        "paymentTermId": 1132659465393197602
      }
    }
  },
  "errorHandling": {
    "onMissingCustomer": "useDefault",
    "onMissingPart": "error"
  },
  "extensions": {
    "monitorClient": {
      "baseUrl": "https://monitor.example.com/api",
      "languageCode": "fi",
      "companyNumber": "42",
      "autoPost": false
    }
  },
  "skuPartMap": {
    "1148951-V": 987654
  }
}
```

**Environment Variables Required:**
```bash
export MONITOR_USERNAME="your_api_username"
export MONITOR_PASSWORD="your_api_password"
```

**Notes:**
- The Monitor ERP credentials are read from environment variables for security, not stored in the configuration file
- **customers mapping with fallback**: Maps known WooCommerce billing.company/billing.email to Monitor ERP CustomerId. When `"onMissingCustomer": "useDefault"`, unknown customers fallback to the first configured CustomerId (1132669047463242814)
- AccountGroupId is NOT used in the current embedded implementation (removed per Monitor ERP API constraints)  
- payment_method from WooCommerce is NOT used - the system uses hardcoded pay_time="30" for payment term resolution
- CategoryString is set via post-creation API call with hardcoded "S-ryhma" value (not derived from customer mapping)

## Monitor ERP API Integration

The embedded business rules integrate with these Monitor ERP API endpoints:

| Business Rule | API Endpoint | Field | Type | Value |
|---|---|---|---|---|
| Customer Group | SetPropertiesCustomerOrder | `CategoryString` | String | "S-ryhma" |
| Row Discount | CreateCustomerOrder | `Discount` | Decimal | 15.0 |
| Payment Terms | SetPropertiesCustomerOrder | `PaymentTermId` | Int64 | 1132659465393197602 |
| Part Lookup | Inventory/Parts | `PartId` | Int64 | Dynamic/Static |

### API Call Sequence

1. **Login**: Authenticate with Monitor ERP
2. **PartId Lookup**: Query `/api/v1/Inventory/Parts?$filter=PartNumber eq 'SKU'` for each unique SKU
3. **Create Order**: POST to `/api/v1/CustomerOrder/CreateCustomerOrder` with main payload
4. **Set Properties**: POST to `/api/v1/CustomerOrder/SetPropertiesCustomerOrder` with PaymentTermId and CategoryString

## Error Handling

**Part Mapping Failures**:
- `"partMappingMode": "error"`: Raises ValueError and stops processing
- `"partMappingMode": "skip"`: Logs warning and omits the problematic row

**API Failures**:
- Connection errors logged and re-raised
- Authentication failures handled by client retry logic
- Invalid responses logged with full context

## Testing

Run the embedded business rules tests:
```bash
# Test core embedded business rules logic
python -m pytest tests/test_business_rules_integration.py -v

# Test complete transformation pipeline
python -m pytest tests/test_api.py::TestAPIAutoPost -v

# Run all tests with coverage
python -m pytest --cov=src/monitor_woo --cov-report=term-missing
```

Test with example WooCommerce order:
```bash
python src/run_example.py
```

## Code Structure

**Key Files**:
- `src/monitor_woo/transformer.py`: Core embedded business rules logic
- `src/monitor_woo/client.py`: Monitor ERP API client with PartId lookup
- `src/monitor_woo/api.py`: Two-phase API integration orchestration
- `config/example.json`: Configuration with embedded business rules setup
- `tests/test_business_rules_integration.py`: Embedded business rules validation

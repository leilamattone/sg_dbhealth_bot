import json
import boto3    # Para interacciones con AWS si es necesario
import urllib.request  # Para enviar mensajes a Slack y health checks (reemplaza requests)
import urllib.parse    # Para codificar URLs y datos
import urllib.error    # Para manejar errores HTTP
import socket    # Para verificar conectividad TCP
from datetime import datetime
import os
import logging
import sys
from collections import deque
from functools import lru_cache

# Configurar logging
logger = logging.getLogger()
logger.setLevel(logging.INFO)

# Nombres amigables para instancias conocidas (configurable vía variable de entorno JSON)
@lru_cache(maxsize=1)
def get_friendly_name_map():
    """Carga el mapa host→alias desde la variable de entorno DB_FRIENDLY_NAMES."""
    raw_mapping = os.environ.get('DB_FRIENDLY_NAMES', '')
    if not raw_mapping:
        return {}

    try:
        parsed = json.loads(raw_mapping)
        if not isinstance(parsed, dict):
            logger.warning("DB_FRIENDLY_NAMES must be a JSON object (host: alias)")
            return {}

        normalized = {}
        for host, alias in parsed.items():
            if not host or not alias:
                continue
            normalized[str(host).lower()] = str(alias)
        return normalized
    except json.JSONDecodeError as exc:
        logger.warning(f"Failed to parse DB_FRIENDLY_NAMES JSON: {str(exc)}")
        return {}


def get_friendly_db_name(host, index):
    """Devuelve un alias legible para el host si está configurado."""
    host_lower = host.lower()
    friendly_map = get_friendly_name_map()
    if host_lower in friendly_map:
        return friendly_map[host_lower]
    return f"SQL Server {index}"


# Cache simple para evitar responder dos veces al mismo evento cuando Slack reintenta
RECENT_EVENT_IDS = deque(maxlen=50)


def is_duplicate_slack_event(event_id):
    """Devuelve True si ya procesamos este event_id recientemente."""
    if not event_id:
        return False
    if event_id in RECENT_EVENT_IDS:
        logger.info(f"Duplicate Slack event detected ({event_id}) - ignoring re-delivery")
        return True
    RECENT_EVENT_IDS.append(event_id)
    return False


def is_slack_retry_event(event):
    """Detecta reintentos de Slack usando los headers X-Slack-Retry-*"""
    headers = event.get('headers') or {}
    if not isinstance(headers, dict):
        return False

    # Normalizar keys a minúsculas para fácil búsqueda
    normalized = {str(key).lower(): value for key, value in headers.items()}
    retry_num = normalized.get('x-slack-retry-num')
    retry_reason = normalized.get('x-slack-retry-reason')

    if retry_num is not None or retry_reason is not None:
        logger.info(
            "Slack retry detected - num=%s reason=%s. Will acknowledge without reprocessing.",
            retry_num,
            retry_reason,
        )
        return True

    return False


def dispatch_async_slack_processing(event):
    """Re-dispatch Slack event de forma asíncrona para responder 200 a Slack rápidamente."""
    function_name = os.environ.get('AWS_LAMBDA_FUNCTION_NAME')
    if not function_name:
        logger.warning("AWS_LAMBDA_FUNCTION_NAME not set - cannot dispatch async processing")
        return False

    try:
        lambda_client = boto3.client('lambda')
        payload = {
            'body': event.get('body'),
            'headers': event.get('headers', {}),
            'isBase64Encoded': event.get('isBase64Encoded', False),
            'async_invocation': True,
        }
        lambda_client.invoke(
            FunctionName=function_name,
            InvocationType='Event',
            Payload=json.dumps(payload).encode('utf-8'),
        )
        logger.info("Async Slack processing dispatched successfully")
        return True
    except Exception as exc:
        logger.error(f"Failed to dispatch async Slack processing: {str(exc)}")
        return False

def lambda_handler(event, context):
    """
    Función Lambda para monitorear salud de múltiples instancias de SQL Server
    Bot @ApiDB para Slack
    
    ARQUITECTURA ACTUAL:
    - Slack Events → Lambda Function URL → Slack API (respuestas)
    
    FLUJOS SOPORTADOS:
    1. Slack Challenge (URL verification)
    2. Slack Events (@ApiDB mentions) 
    """
    
    # Logging detallado para debug
    print("=== LAMBDA HANDLER START ===")
    print(f"Event type: {type(event)}")
    print(f"Event keys: {list(event.keys()) if isinstance(event, dict) else 'Not dict'}")
    print(f"Full event: {json.dumps(event, indent=2)}")
    
    try:
        # Detectar tipo de request
        request_type = detect_request_type(event)
        print(f"Request type detected: {request_type}")
        
        if request_type == "slack_challenge":
            print("=== PROCESSING SLACK CHALLENGE ===")
            # Manejar Slack URL verification challenge
            # Challenge puede estar en event directo o en body
            challenge_value = None
            
            if 'challenge' in event:
                challenge_value = event['challenge']
                print(f"✅ Challenge found in event root: {challenge_value}")
            elif 'body' in event and event['body']:
                print(f"Checking body: {event['body']}")
                try:
                    if isinstance(event['body'], str):
                        body = json.loads(event['body'])
                        print(f"✅ Body parsed from string: {json.dumps(body, indent=2)}")
                    else:
                        body = event['body']
                        print(f"✅ Body is already object: {json.dumps(body, indent=2)}")
                    
                    challenge_value = body.get('challenge')
                    print(f"Challenge extracted from body: {challenge_value}")
                    
                except (json.JSONDecodeError, TypeError) as parse_error:
                    print(f"❌ Error parsing body: {parse_error}")
                    print(f"Raw body content: {repr(event.get('body', 'No body'))}")
            
            if challenge_value:
                print(f"🎉 SUCCESS: Responding to Slack challenge with: {challenge_value}")
                response = {
                    'statusCode': 200,
                    'headers': {
                        'Content-Type': 'text/plain',
                        'Access-Control-Allow-Origin': '*'
                    },
                    'body': challenge_value
                }
                print(f"Response being sent: {json.dumps(response, indent=2)}")
                return response
            else:
                print("❌ FAILURE: Challenge detected but value not found")
                print(f"Event analysis:")
                print(f"  - Event type: {type(event)}")
                print(f"  - Has 'challenge' key: {'challenge' in event if isinstance(event, dict) else False}")
                print(f"  - Has 'body' key: {'body' in event if isinstance(event, dict) else False}")
                print(f"  - Body type: {type(event.get('body')) if isinstance(event, dict) else 'No event dict'}")
                
                error_response = {
                    'statusCode': 400,
                    'headers': {'Content-Type': 'text/plain'},
                    'body': 'Challenge value not found'
                }
                print(f"Error response: {json.dumps(error_response, indent=2)}")
                return error_response
            
        elif request_type == "slack_event":
            print("=== PROCESSING SLACK EVENT ===")
            # Evitar reintento duplicado usando headers enviados por Slack
            if not event.get('async_invocation') and is_slack_retry_event(event):
                print("Slack retry detected via headers - acknowledging without processing")
                return create_response(200, "Retry ignored")

            if event.get('async_invocation'):
                print("=== ASYNC SLACK EVENT EXECUTION ===")
                return handle_slack_event(event, context)

            # Despachar procesamiento asíncrono para responder dentro de 3s a Slack
            if dispatch_async_slack_processing(event):
                print("Slack event accepted for async processing")
                return create_response(200, "Accepted for async processing")

            print("Async dispatch failed - falling back to synchronous processing")
            return handle_slack_event(event, context)
            
        else:
            print(f"❌ UNKNOWN REQUEST TYPE: {request_type}")
            print(f"Event analysis for unknown type:")
            print(f"  - Event keys: {list(event.keys()) if isinstance(event, dict) else 'Not dict'}")
            print(f"  - Event preview: {json.dumps(event)[:300]}...")
            
            error_response = create_response(400, "Unsupported request type")
            print(f"Unknown type response: {json.dumps(error_response, indent=2)}")
            return error_response
        
    except Exception as e:
        print(f"💥 CRITICAL ERROR in lambda_handler: {str(e)}")
        print(f"Error type: {type(e)}")
        print(f"Full event on error: {json.dumps(event, indent=2)}")
        import traceback
        print(f"Full traceback: {traceback.format_exc()}")
        
        # Para Slack, enviar notificación de error
        try:
            error_message = create_error_slack_message(str(e))
            send_slack_response(os.environ.get('SLACK_BOT_TOKEN', ''), error_message, 
                              get_response_channel(event), True)
        except Exception as slack_error:
            print(f"Failed to send error notification to Slack: {str(slack_error)}")
            
        error_response = create_response(500, {'error': str(e)})
        print(f"Exception response: {json.dumps(error_response, indent=2)}")
        return error_response

def detect_request_type(event):
    """
    Detecta si es una request de Slack o challenge
    """
    print("=== DETECTING REQUEST TYPE ===")
    print(f"Event type: {type(event)}")
    print(f"Event is dict: {isinstance(event, dict)}")
    
    # PASO 1: Verificar challenge directamente en event (Lambda Function URL directo)
    if isinstance(event, dict) and 'challenge' in event:
        print("✅ Found challenge directly in event root")
        return "slack_challenge"
    
    # PASO 2: Verificar challenge en body (Slack Event Subscriptions)
    try:
        if isinstance(event, dict) and 'body' in event and event['body']:
            print(f"Checking body: type={type(event['body'])}, content preview: {str(event['body'])[:100]}")
            
            # Parsear body si es string JSON
            if isinstance(event['body'], str):
                print("Body is string, attempting JSON parse...")
                body = json.loads(event['body'])
                print(f"✅ Body parsed successfully: {json.dumps(body, indent=2)}")
            else:
                print("Body is already object")
                body = event['body']
            
            # Challenge puede estar en el body
            if 'challenge' in body:
                print(f"✅ Found challenge in body: {body['challenge']}")
                return "slack_challenge"
            else:
                print(f"❌ No challenge found in body. Body keys: {list(body.keys()) if isinstance(body, dict) else 'Not dict'}")
                
    except (json.JSONDecodeError, TypeError) as e:
        print(f"❌ Error parsing body as JSON: {e}")
        print(f"Raw body: {repr(event.get('body', 'No body'))}")
    
    # PASO 3: Event de Slack (body con evento JSON)
    if detect_slack_event(event):
        print("✅ Detected as slack_event")
        return "slack_event"
    
    print("❌ Unknown request type")
    return "unknown"

def handle_slack_event(event, context):
    """
    Maneja eventos normales de Slack (@ApiDB mentions)
    """
    # Parsear el body para detectar reintentos duplicados
    try:
        if isinstance(event.get('body'), str):
            body = json.loads(event['body'])
        else:
            body = event.get('body', {})
    except json.JSONDecodeError:
        body = {}

    event_id = body.get('event_id') or body.get('event', {}).get('client_msg_id')
    if is_duplicate_slack_event(event_id):
        return create_response(200, "Duplicate event ignored")

    # Verificar si debe responder a este mensaje
    if not should_respond_to_message(event):
        logger.info("Message ignored - not a mention or relevant keyword")
        return create_response(200, "Message ignored")
    
    # Obtener canal de respuesta (del evento de Slack o default)
    response_channel = get_response_channel(event)
    
    # Configuración
    databases_config = get_databases_config()
    slack_token = os.environ['SLACK_BOT_TOKEN']
    
    if not databases_config:
        error_msg = "❌ No se encontraron bases de datos configuradas para monitorear."
        send_slack_response(slack_token, create_simple_message(error_msg), response_channel, True)
        return create_response(400, "No databases configured")
    
    # Realizar health check en todas las bases configuradas
    all_results = []
    critical_databases = []
    warning_databases = []
    healthy_databases = []
    
    for db_config in databases_config:
        logger.info(f"Checking database: {db_config['name']}")
        health_result = check_database_health(db_config)
        all_results.append(health_result)
        
        # Clasificar por estado
        if health_result['status'] == 'CRITICAL':
            critical_databases.append(health_result)
        elif health_result['status'] == 'WARNING':
            warning_databases.append(health_result)
        else:
            healthy_databases.append(health_result)
    
    # Crear y enviar respuesta (siempre, no solo cuando hay problemas)
    slack_message = create_slack_status_response(
        all_results, critical_databases, warning_databases, healthy_databases, True
    )
    send_slack_response(slack_token, slack_message, response_channel, True)
    
    logger.info(f"Status response sent to Slack. Total DBs: {len(all_results)}, "
               f"Critical: {len(critical_databases)}, Warning: {len(warning_databases)}, "
               f"Healthy: {len(healthy_databases)}")
    
    return create_response(200, {
        'message': 'Database status check completed',
        'databases_checked': len(all_results),
        'critical_count': len(critical_databases),
        'warning_count': len(warning_databases),
        'healthy_count': len(healthy_databases),
        'results': all_results
    })


def detect_slack_event(event):
    """
    Detecta si el evento es de Slack validando la estructura
    """
    try:
        # Parsear el body si es string
        if isinstance(event.get('body'), str):
            body = json.loads(event['body'])
        else:
            body = event.get('body', {})
        
        # Verificar si tiene estructura de evento de Slack
        if 'event' in body and 'type' in body['event']:
            return True
            
        # También verificar formato directo de evento
        if 'type' in body and body.get('type') in ['app_mention', 'message']:
            return True
            
        return False
    except (json.JSONDecodeError, KeyError):
        return False


def should_respond_to_message(event):
    """
    Determina si el bot debe responder a este mensaje
    Ahora responde a @ApiDB en cualquier canal
    """
    try:
        # Parsear el body si es string
        if isinstance(event.get('body'), str):
            body = json.loads(event['body'])
        else:
            body = event.get('body', {})
        
        # Obtener el evento interno
        slack_event = body.get('event', body)
        
        # Ignorar mensajes generados por bots (incluyendo este bot) para evitar loops
        if slack_event.get('bot_id'):
            logger.info("Ignoring event generated by a bot (bot_id present)")
            return False
        if slack_event.get('subtype') == 'bot_message':
            logger.info("Ignoring bot_message subtype to prevent response loops")
            return False
        bot_user_id = next(
            (
                auth.get('user_id')
                for auth in body.get('authorizations', [])
                if auth.get('is_bot') and auth.get('user_id')
            ),
            None,
        )
        if bot_user_id and slack_event.get('user') == bot_user_id:
            logger.info("Ignoring event from this bot user to avoid self-trigger")
            return False

        # Obtener tipo de evento y texto
        event_type = slack_event.get('type', '')
        text = slack_event.get('text', '').lower()
        
        logger.info(f"Slack event type: {event_type}, text preview: {text[:100]}...")
        
        # Responder a menciones directas (@ApiDB)
        if event_type == 'app_mention':
            # Detect mentions tanto por display name (@ApiDB) como por ID (<@U123...>)
            mention_tokens = ['@apidb', 'apidb']
            if bot_user_id:
                mention_tokens.append(f"<@{bot_user_id}>".lower())

            if any(token in text for token in mention_tokens):
                logger.info("Responding to @ApiDB mention - will reply in the same channel")
                return True
        
        # Responder a mensajes directos al bot que contengan palabras clave
        elif event_type == 'message':
            # Verificar si es un mensaje directo (DM)
            channel_type = slack_event.get('channel_type', '')
            channel = slack_event.get('channel', '')
            
            # Si es DM o contiene @ApiDB
            if channel_type == 'im' or '@apidb' in text or 'apidb' in text:
                # Buscar palabras clave relevantes
                keywords = ['status', 'health', 'database', 'db', 'check', 'monitor', 'apidb']
                if any(keyword in text for keyword in keywords):
                    logger.info(f"Responding to message with keywords in {'DM' if channel_type == 'im' else 'channel'}")
                    return True
        
        logger.info(f"Not responding to message: type={event_type}, no @ApiDB mention or keywords")
        return False
        
    except Exception as e:
        logger.error(f"Error in should_respond_to_message: {str(e)}")
        return False


def get_response_channel(event):
    """
    Obtiene el canal donde enviar la respuesta
    Ahora puede ser cualquier canal donde se mencionó @ApiDB
    """
    try:
        # Parsear el body si es string
        if isinstance(event.get('body'), str):
            body = json.loads(event['body'])
        else:
            body = event.get('body', {})
        
        # Obtener el evento interno
        slack_event = body.get('event', body)
        
        # Canal del evento (donde se mencionó @ApiDB)
        channel = slack_event.get('channel')
        if channel:
            logger.info(f"@ApiDB mentioned in channel: {channel} - responding in same channel")
            return channel
        
        # Fallback al canal por defecto si no se puede determinar
        default_channel = os.environ.get('SLACK_CHANNEL', '#health-database')
        logger.info(f"Using default channel: {default_channel}")
        return default_channel
        
    except Exception as e:
        logger.error(f"Error getting response channel: {str(e)}")
        return os.environ.get('SLACK_CHANNEL', '#health-database')


def get_databases_config():
    """
    Obtiene la configuración de las bases de datos desde variables de entorno
    """
    try:
        # Intentar obtener configuración desde JSON
        instances_json = os.environ.get('SQLSERVER_INSTANCES')
        if instances_json:
            return json.loads(instances_json)
        
        # Fallback a configuración individual usando nuevas variables
        db_servers = os.environ.get('DB_SERVERS', '')
        if db_servers:
            servers = [server.strip() for server in db_servers.split(',') if server.strip()]
            return [{
                'name': get_friendly_db_name(server, i + 1),
                'host': server,
                'port': int(os.environ.get('DB_PORT', 1433)),
                'database': os.environ.get('DB_DATABASE', 'master')
            } for i, server in enumerate(servers)]
        
        # Fallback legacy
        host = os.environ.get('SQLSERVER_HOST')
        if host:
            return [{
                'name': os.environ.get('SQLSERVER_NAME', get_friendly_db_name(host, 1)),
                'host': host,
                'port': int(os.environ.get('SQLSERVER_PORT', 1433)),
                'database': os.environ.get('SQLSERVER_DATABASE', 'master')
            }]
        
        return []
        
    except Exception as e:
        logger.error(f"Error parsing databases config: {str(e)}")
        return []


def check_database_health(db_config):
    """
    Verifica el estado de salud de una base de datos usando TCP connectivity y HTTP health checks
    Con opción de queries SQL detalladas si están disponibles las credenciales
    """
    result = {
        'name': db_config['name'],
        'host': db_config['host'],
        'status': 'UNKNOWN',
        'connection_time': None,
        'error': None
    }
    
    try:
        start_time = datetime.now()
        
        # MÉTODO 1: Verificar conectividad TCP al puerto SQL Server
        tcp_success = check_tcp_connectivity(db_config['host'], db_config.get('port', 1433))
        
        connection_time = (datetime.now() - start_time).total_seconds()
        result['connection_time'] = connection_time
        
        if tcp_success:
            # MÉTODO 2: Intentar HTTP health check si existe endpoint
            http_status = check_http_health_endpoint(db_config)
            
            # MÉTODO 3: Intentar queries SQL detalladas si hay credenciales
            sql_metrics, sql_error = check_sql_detailed_health(db_config)
            
            if sql_metrics:
                # Usar métricas reales de SQL Server
                result.update({
                    'status': determine_health_status_from_sql(sql_metrics, connection_time),
                    'tcp_check': 'SUCCESS',
                    'http_check': http_status,
                    'sql_check': 'SUCCESS',
                    'active_connections': sql_metrics.get('active_connections', 0),
                    'blocked_processes': sql_metrics.get('blocked_processes', 0),
                    'cpu_usage': sql_metrics.get('cpu_usage', 0),
                    'memory_usage': sql_metrics.get('memory_usage', 0),
                    'lock_count': sql_metrics.get('lock_count', 0),
                    'note': 'Health check via TCP + HTTP + SQL queries'
                })
            else:
                result.update({
                    'status': 'CRITICAL',
                    'tcp_check': 'SUCCESS',
                    'http_check': http_status,
                    'sql_check': 'FAILED',
                    'error': sql_error or 'Unable to establish SQL connection for detailed metrics',
                    'note': 'Health check via TCP + HTTP (SQL connection failed)'
                })
        else:
            result.update({
                'status': 'CRITICAL',
                'tcp_check': 'FAILED',
                'error': f'Cannot connect to {db_config["host"]}:{db_config.get("port", 1433)}'
            })
        
        logger.info(f"Database {db_config['name']}: {result['status']} (TCP: {connection_time:.2f}s)")
        
    except Exception as e:
        result.update({
            'status': 'CRITICAL',
            'error': str(e)
        })
        logger.error(f"Database {db_config['name']} health check failed: {str(e)}")
    
    return result


def check_sql_detailed_health(db_config):
    """Obtiene métricas SQL reales. Devuelve (metrics, error_message)."""
    try:
        username = os.environ.get('DB_USERNAME') or os.environ.get('SQLSERVER_USER')
        password = os.environ.get('DB_PASSWORD') or os.environ.get('SQLSERVER_PASSWORD')

        if not username or not password:
            error_msg = f"No SQL credentials available for {db_config['name']}"
            logger.info(f"{error_msg} - skipping SQL detailed checks")
            return None, error_msg

        try:
            import pyodbc
            logger.info("pyodbc import ok from %s", getattr(pyodbc, "__file__", "unknown location"))
        except ImportError as exc:
            error_msg = (
                "pyodbc not available - SQL connectivity not possible"
            )
            logger.warning(
                "%s. reason=%s | sys.path=%s | LD_LIBRARY_PATH=%s",
                error_msg,
                exc,
                sys.path,
                os.environ.get("LD_LIBRARY_PATH", "<not set>")
            )
            try:
                opt_listing = {
                    "/opt": os.listdir("/opt"),
                    "/opt/lib": os.listdir("/opt/lib") if os.path.isdir("/opt/lib") else "<missing>",
                    "/opt/lib64": os.listdir("/opt/lib64") if os.path.isdir("/opt/lib64") else "<missing>",
                    "/opt/python/lib": os.listdir("/opt/python/lib") if os.path.isdir("/opt/python/lib") else "<missing>",
                }
                logger.warning("/opt directory snapshot: %s", opt_listing)
            except Exception as opt_exc:
                logger.warning("Failed to inspect /opt directories: %s", opt_exc)
            return None, error_msg

        logger.info(
            "ODBC env - LD_LIBRARY_PATH=%s ODBCSYSINI=%s ODBCINSTINI=%s",
            os.environ.get("LD_LIBRARY_PATH"),
            os.environ.get("ODBCSYSINI"),
            os.environ.get("ODBCINSTINI"),
        )
        try:
            logger.info(
                "odbcinst.ini present (legacy path)=%s modern path=%s",
                os.path.exists("/opt/odbcinst.ini"),
                os.path.exists("/opt/etc/odbcinst.ini"),
            )
            logger.info("/opt/lib64 contents: %s", os.listdir("/opt/lib64"))
        except Exception as opt_state_exc:
            logger.warning("Failed inspecting /opt layout after pyodbc import: %s", opt_state_exc)

        # Forzar siempre la ruta directa del driver para evitar problemas con odbcinst.ini
        driver_override = os.environ.get("ODBC_DRIVER_PATH")
        if driver_override:
            driver_path = driver_override
            logger.info(f"Using ODBC driver from env override: {driver_path}")
        else:
            # Usar el archivo real, no el symlink que puede fallar en Lambda
            driver_path = "/opt/lib64/libmsodbcsql-17.10.so.6.1"
            logger.info(f"Using default ODBC driver path: {driver_path}")
        
        if not os.path.exists(driver_path):
            error_msg = f"ODBC driver not found at {driver_path}"
            logger.error(error_msg)
            # Intentar buscar el archivo real si el path no existe
            try:
                lib64_files = os.listdir("/opt/lib64")
                mssql_drivers = [f for f in lib64_files if f.startswith("libmsodbcsql-17")]
                logger.error(f"Available mssql drivers in /opt/lib64: {mssql_drivers}")
            except Exception as list_exc:
                logger.error(f"Failed to list /opt/lib64: {list_exc}")
            return None, error_msg

        connection_string = (
            f"DRIVER={driver_path};"
            f"SERVER={db_config['host']},{db_config.get('port', 1433)};"
            f"DATABASE={db_config.get('database', 'master')};"
            f"UID={username};PWD={password};Encrypt=yes;TrustServerCertificate=yes"
        )

        conn = pyodbc.connect(connection_string, timeout=10)
        cursor = conn.cursor()

        metrics = {}

        cursor.execute(
            """
            SELECT COUNT(*) AS Conexiones
            FROM sys.dm_exec_sessions
            WHERE is_user_process = 1
            """
        )
        metrics['active_connections'] = cursor.fetchone()[0]

        cursor.execute(
            """
            SELECT COUNT(*) AS BlockedCount
            FROM sys.dm_exec_requests
            WHERE blocking_session_id <> 0
            """
        )
        metrics['blocked_processes'] = cursor.fetchone()[0]

        cursor.execute(
            """
            SELECT COUNT(*) AS LockCount
            FROM sys.dm_tran_locks
            """
        )
        metrics['lock_count'] = cursor.fetchone()[0]

        cursor.execute(
            """
            SELECT 
                (SELECT cntr_value FROM sys.dm_os_performance_counters WHERE counter_name = 'Processor Queue Length') AS cpu_queue,
                (SELECT cntr_value FROM sys.dm_os_performance_counters WHERE counter_name LIKE '%Memory Grants Pending%') AS memory_grants
            """
        )
        row = cursor.fetchone()
        if row:
            metrics['cpu_usage'] = min(int(row[0] or 0) * 10, 100)
            metrics['memory_usage'] = min(int(row[1] or 0) * 5, 100)

        cursor.close()
        conn.close()

        logger.info(f"SQL metrics retrieved for {db_config['name']}: {metrics}")
        return metrics, None

    except Exception as e:
        error_msg = f"SQL detailed health check failed for {db_config['name']}: {str(e)}"
        logger.warning(error_msg)
        return None, error_msg


def determine_health_status_from_sql(sql_metrics, connection_time):
    """
    Determina el estado de salud basado en métricas SQL reales
    """
    # Reglas basadas en métricas reales
    if sql_metrics['blocked_processes'] > 5:
        return 'CRITICAL'  # Muchos bloqueos
    elif connection_time > 10:
        return 'CRITICAL'  # Muy lento
    elif sql_metrics['blocked_processes'] > 0 or connection_time > 5:
        return 'WARNING'   # Algunos bloqueos o lento
    elif sql_metrics['cpu_usage'] > 80 or sql_metrics['memory_usage'] > 90:
        return 'WARNING'   # Alta utilización
    else:
        return 'HEALTHY'   # Todo bien


def check_tcp_connectivity(host, port, timeout=10):
    """
    Verifica conectividad TCP a un host y puerto específico
    """
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        result = sock.connect_ex((host, port))
        sock.close()
        return result == 0
    except Exception as e:
        logger.error(f"TCP connectivity check failed for {host}:{port} - {str(e)}")
        return False


def check_http_health_endpoint(db_config):
    """Verifica endpoints HTTP si están configurados explícitamente."""
    host = db_config['host']
    host_lower = host.lower()

    # Intentar obtener endpoints configurados por variable de entorno
    endpoints_json = os.environ.get('DB_HEALTH_HTTP_ENDPOINTS', '').strip()
    configured_urls = []
    if endpoints_json:
        try:
            parsed = json.loads(endpoints_json)
            if isinstance(parsed, dict):
                raw_urls = parsed.get(host_lower) or parsed.get(host)
                if isinstance(raw_urls, list):
                    configured_urls = [str(url) for url in raw_urls if url]
                elif isinstance(raw_urls, str):
                    configured_urls = [raw_urls]
            else:
                logger.warning("DB_HEALTH_HTTP_ENDPOINTS must be a JSON object {\"host\": [urls]} or string")
        except json.JSONDecodeError as exc:
            logger.warning(f"Failed to parse DB_HEALTH_HTTP_ENDPOINTS JSON: {str(exc)}")

    default_enabled = os.environ.get('ENABLE_DEFAULT_HTTP_HEALTH_CHECKS', '').lower() == 'true'
    if not configured_urls and not default_enabled:
        return 'NOT_AVAILABLE'

    possible_urls = list(configured_urls)
    if not possible_urls and default_enabled:
        possible_urls = [
            f"http://{host}:8080/health",
            f"https://{host}:8443/health",
            f"http://{host}:5000/api/health",
        ]

    for url in possible_urls:
        try:
            req = urllib.request.Request(url)
            with urllib.request.urlopen(req, timeout=3) as response:
                if response.getcode() == 200:
                    logger.info(f"HTTP health check SUCCESS for {url}")
                    return 'SUCCESS'
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError):
            continue

    return 'NOT_AVAILABLE'


def create_slack_status_response(all_results, critical_databases, warning_databases, healthy_databases, include_details=True):
    """
    Crea la respuesta formateada para Slack
    Ahora menciona que fue activado por @ApiDB
    """
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S UTC")
    
    # Header del mensaje
    if critical_databases:
        status_emoji = "🔴"
        status_text = "CRITICAL ISSUES DETECTED"
    elif warning_databases:
        status_emoji = "🟡"  
        status_text = "WARNING CONDITIONS"
    else:
        status_emoji = "🟢"
        status_text = "ALL SYSTEMS HEALTHY"
    
    message_parts = [
        f"{status_emoji} *DATABASE STATUS REPORT*",
        f"📊 *Status:* {status_text}",
        f"🕐 *Checked:* {timestamp}",
        f"🤖 *Triggered by:* @ApiDB mention",
        f"📈 *Total Databases:* {len(all_results)} | ✅ Healthy: {len(healthy_databases)} | ⚠️ Warning: {len(warning_databases)} | ❌ Critical: {len(critical_databases)}",
        ""
    ]
    
    # Detalles por categoría
    if critical_databases and include_details:
        message_parts.append("🔴 *CRITICAL DATABASES:*")
        for db in critical_databases:
            error_info = f" - Error: {db.get('error', 'Unknown')}" if db.get('error') else ""
            conn_time = f" ({db['connection_time']:.2f}s)" if db.get('connection_time') else ""
            blocked = f" | Blocked: {db.get('blocked_processes', 0)}" if db.get('blocked_processes', 0) > 0 else ""
            message_parts.append(f"   • *{db['name']}*{conn_time}{blocked}{error_info}")
        message_parts.append("")
    
    if warning_databases and include_details:
        message_parts.append("🟡 *WARNING DATABASES:*")
        for db in warning_databases:
            conn_time = f" ({db['connection_time']:.2f}s)" if db.get('connection_time') else ""
            cpu_info = f" | CPU: {db.get('cpu_usage', 0)}%" if db.get('cpu_usage') else ""
            message_parts.append(f"   • *{db['name']}*{conn_time}{cpu_info}")
        message_parts.append("")
    
    if healthy_databases:
        message_parts.append("🟢 *HEALTHY DATABASES:*")
        if include_details:
            for db in healthy_databases:
                conn_time = f" ({db['connection_time']:.2f}s)" if db.get('connection_time') else ""
                connections = f" | Conn: {db.get('active_connections', 0)}" if db.get('active_connections') else ""
                message_parts.append(f"   • {db['name']}{conn_time}{connections}")
        else:
            db_names = [db['name'] for db in healthy_databases]
            message_parts.append(f"   • {', '.join(db_names)}")
    
    return "\n".join(message_parts)


def create_simple_message(text):
    """
    Crea un mensaje simple para Slack
    """
    return text


def create_error_slack_message(error):
    """
    Crea mensaje de error para Slack
    """
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S UTC")
    return f"❌ *@ApiDB Error*\n🕐 {timestamp}\n📝 {error}"


def send_slack_response(token, message, channel, as_user=True):
    """
    Envía mensaje a Slack usando urllib en lugar de requests
    """
    try:
        url = "https://slack.com/api/chat.postMessage"
        
        payload = {
            "channel": channel,
            "text": message,
            "as_user": as_user
        }
        
        # Convertir payload a JSON
        data = json.dumps(payload).encode('utf-8')
        
        # Crear request con headers
        req = urllib.request.Request(url, data=data)
        req.add_header('Authorization', f'Bearer {token}')
        req.add_header('Content-Type', 'application/json')
        
        # Enviar request
        with urllib.request.urlopen(req, timeout=30) as response:
            response_data = json.loads(response.read().decode('utf-8'))
        
        if response_data.get('ok'):
            logger.info(f"Message sent successfully to channel: {channel}")
            return True
        else:
            logger.error(f"Failed to send message: {response_data.get('error', 'Unknown error')}")
            return False
            
    except Exception as e:
        logger.error(f"Error sending Slack message: {str(e)}")
        return False


def create_response(status_code, body, headers=None):
    """Construye la respuesta HTTP para Lambda Function URL / API Gateway."""
    response_headers = {
        'Access-Control-Allow-Origin': '*'
    }

    if headers:
        response_headers.update(headers)

    if isinstance(body, (dict, list)):
        response_headers.setdefault('Content-Type', 'application/json')
        body_str = json.dumps(body)
    else:
        response_headers.setdefault('Content-Type', 'text/plain')
        body_str = str(body) if body is not None else ''

    return {
        'statusCode': status_code,
        'headers': response_headers,
        'body': body_str
    }

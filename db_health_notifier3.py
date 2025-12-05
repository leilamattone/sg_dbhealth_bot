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
import re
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
    Función Lambda para monitorear salud de múltiples instancias de RDS SQL Server
    Bot @ApiDB para Slack - VERSION 3 (conexión directa con pymssql)
    
    ARQUITECTURA ACTUAL:
    - Slack Events → Lambda Function URL → Slack API (respuestas)
    
    FLUJOS SOPORTADOS:
    1. Slack Challenge (URL verification)
    2. Slack Events (@ApiDB mentions) 
    """
    
    # Logging detallado para debug
    print("=== LAMBDA HANDLER START (v3 - pymssql) ===")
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
    Ahora soporta comandos slash: @ApiDB /comando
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
    
    # Extraer comando si existe
    command = extract_command_from_message(event)
    
    # Ejecutar comando específico o health check normal
    if command == 'menu' or command == 'help' or command == 'ayuda':
        logger.info("Showing menu/help for all available commands")
        help_message = create_help_menu()
        send_slack_response(slack_token, help_message, response_channel, True)
        
        return create_response(200, {
            'message': 'Help menu displayed',
            'command': command
        })
    
    elif command == 'sp_who2':
        logger.info("Executing sp_who2 command (filtered) for all databases")
        results = execute_sp_who2_command(databases_config, filter_system=True)
        slack_message = format_sp_who2_response(results, filtered=True)
        send_slack_response(slack_token, slack_message, response_channel, True)
        
        return create_response(200, {
            'message': 'sp_who2 command executed',
            'databases_checked': len(results)
        })
    
    elif command == 'sp_who2_all':
        logger.info("Executing sp_who2_all command (unfiltered) for all databases")
        results = execute_sp_who2_command(databases_config, filter_system=False)
        slack_message = format_sp_who2_response(results, filtered=False)
        send_slack_response(slack_token, slack_message, response_channel, True)
        
        return create_response(200, {
            'message': 'sp_who2_all command executed',
            'databases_checked': len(results)
        })
    
    elif command == 'bloqueos_activos':
        logger.info("Executing bloqueos_activos command for all databases")
        results = execute_blocking_analysis_command(databases_config)
        slack_message = format_blocking_analysis_response(results)
        send_slack_response(slack_token, slack_message, response_channel, True)
        
        return create_response(200, {
            'message': 'bloqueos_activos command executed',
            'databases_checked': len(results)
        })
    
    elif command == 'locks':
        logger.info("Executing locks command for all databases")
        results = execute_locks_command(databases_config)
        slack_message = format_locks_response(results)
        send_slack_response(slack_token, slack_message, response_channel, True)
        
        return create_response(200, {
            'message': 'locks command executed',
            'databases_checked': len(results)
        })
    
    elif command == 'mayor_consumo':
        logger.info("Executing mayor_consumo command for all databases")
        results = execute_top_cpu_queries_command(databases_config)
        slack_message = format_top_cpu_queries_response(results)
        send_slack_response(slack_token, slack_message, response_channel, True)
        
        return create_response(200, {
            'message': 'mayor_consumo command executed',
            'databases_checked': len(results)
        })
    
    elif command == 'reads':
        logger.info("Executing reads command for all databases")
        results = execute_top_reads_queries_command(databases_config)
        slack_message = format_top_reads_queries_response(results)
        send_slack_response(slack_token, slack_message, response_channel, True)
        
        return create_response(200, {
            'message': 'reads command executed',
            'databases_checked': len(results)
        })
    
    elif command == 'writes':
        logger.info("Executing writes command for all databases")
        results = execute_top_writes_queries_command(databases_config)
        slack_message = format_top_writes_queries_response(results)
        send_slack_response(slack_token, slack_message, response_channel, True)
        
        return create_response(200, {
            'message': 'writes command executed',
            'databases_checked': len(results)
        })
    
    elif command:
        # Comando no reconocido
        error_msg = f"❌ Comando no reconocido: `/{command}`\n\n💡 Usa `@ApiDB /menu` para ver todos los comandos disponibles"
        send_slack_response(slack_token, error_msg, response_channel, True)
        return create_response(200, "Unknown command")
    
    # Health check normal (sin comando)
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


def extract_command_from_message(event):
    """
    Extrae el comando slash del mensaje de Slack
    Ejemplo: "@ApiDB /sp_who2" -> "sp_who2"
    Retorna None si no hay comando
    """
    try:
        if isinstance(event.get('body'), str):
            body = json.loads(event['body'])
        else:
            body = event.get('body', {})
        
        slack_event = body.get('event', body)
        text = slack_event.get('text', '')
        
        # Buscar patrón /comando después de mención
        # Patrón: cualquier mención seguida de espacio y /comando
        pattern = r'(?:<@[A-Z0-9]+>|@apidb)\s+/([a-z0-9_]+)'
        match = re.search(pattern, text, re.IGNORECASE)
        
        if match:
            command = match.group(1).lower()
            logger.info(f"Command extracted from message: {command}")
            return command
        
        return None
        
    except Exception as e:
        logger.error(f"Error extracting command: {str(e)}")
        return None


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
    Verifica el estado de salud de una base de datos RDS SQL Server
    Con conexión directa usando pymssql (sin ODBC)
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
            
            # MÉTODO 3: Queries SQL directas con pymssql
            sql_metrics, sql_error = check_sql_detailed_health_pymssql(db_config)
            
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
                    'note': 'Health check via TCP + SQL queries (pymssql direct connection)'
                })
            else:
                result.update({
                    'status': 'CRITICAL',
                    'tcp_check': 'SUCCESS',
                    'http_check': http_status,
                    'sql_check': 'FAILED',
                    'error': sql_error or 'Unable to establish SQL connection for detailed metrics',
                    'note': 'Health check via TCP only (SQL connection failed)'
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


def check_sql_detailed_health_pymssql(db_config):
    """
    Obtiene métricas SQL usando pymssql (conexión directa sin ODBC).
    Devuelve (metrics, error_message).
    """
    try:
        username = os.environ.get('DB_USERNAME') or os.environ.get('SQLSERVER_USER')
        password = os.environ.get('DB_PASSWORD') or os.environ.get('SQLSERVER_PASSWORD')

        if not username or not password:
            error_msg = f"No SQL credentials available for {db_config['name']}"
            logger.info(f"{error_msg} - skipping SQL detailed checks")
            return None, error_msg

        try:
            import pymssql
            logger.info("pymssql import ok from %s", getattr(pymssql, "__file__", "unknown location"))
        except ImportError as exc:
            error_msg = "pymssql not available - SQL connectivity not possible"
            logger.warning(
                "%s. reason=%s | sys.path=%s",
                error_msg,
                exc,
                sys.path
            )
            return None, error_msg

        # Conexión directa con pymssql (mucho más simple que pyodbc)
        logger.info(f"Connecting to {db_config['host']}:{db_config.get('port', 1433)} with pymssql")
        
        conn = pymssql.connect(
            server=db_config['host'],
            port=db_config.get('port', 1433),
            user=username,
            password=password,
            database=db_config.get('database', 'master'),
            timeout=10,
            login_timeout=10
        )
        
        cursor = conn.cursor()
        metrics = {}

        # Query 1: Conexiones activas
        cursor.execute(
            """
            SELECT COUNT(*) AS Conexiones
            FROM sys.dm_exec_sessions
            WHERE is_user_process = 1
            """
        )
        row = cursor.fetchone()
        metrics['active_connections'] = row[0] if row else 0

        # Query 2: Procesos bloqueados
        cursor.execute(
            """
            SELECT COUNT(*) AS BlockedCount
            FROM sys.dm_exec_requests
            WHERE blocking_session_id <> 0
            """
        )
        row = cursor.fetchone()
        metrics['blocked_processes'] = row[0] if row else 0

        # Query 3: Lock count
        cursor.execute(
            """
            SELECT COUNT(*) AS LockCount
            FROM sys.dm_tran_locks
            """
        )
        row = cursor.fetchone()
        metrics['lock_count'] = row[0] if row else 0

        # Query 4: Performance counters (CPU y Memory)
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
        else:
            metrics['cpu_usage'] = 0
            metrics['memory_usage'] = 0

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
        f"{status_emoji} *RDS DATABASE STATUS REPORT*",
        f"📊 *Status:* {status_text}",
        f"🕐 *Checked:* {timestamp}",
        f"🤖 *Triggered by:* @ApiDB mention",
        f"🔧 *Connection:* Direct pymssql (no ODBC)",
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
                
                # Métricas detalladas siempre visibles
                metrics = []
                if db.get('active_connections') is not None:
                    metrics.append(f"Conn: {db['active_connections']}")
                if db.get('blocked_processes') is not None:
                    metrics.append(f"Blocked: {db['blocked_processes']}")
                if db.get('lock_count') is not None:
                    metrics.append(f"Locks: {db['lock_count']}")
                if db.get('cpu_usage') is not None:
                    metrics.append(f"CPU: {db['cpu_usage']}%")
                if db.get('memory_usage') is not None:
                    metrics.append(f"Mem: {db['memory_usage']}%")
                
                metrics_str = " | ".join(metrics) if metrics else ""
                message_parts.append(f"   • {db['name']}{conn_time} | {metrics_str}")
        else:
            db_names = [db['name'] for db in healthy_databases]
            message_parts.append(f"   • {', '.join(db_names)}")
    
    return "\n".join(message_parts)


def execute_sp_who2_command(databases_config, filter_system=True):
    """
    Ejecuta sp_who2 'active' en todas las instancias y retorna top 10 procesos problemáticos
    ordenados por CPUTime descendente
    
    Args:
        databases_config: Lista de configuraciones de bases de datos
        filter_system: Si True, filtra procesos del sistema. Si False, muestra todos.
    """
    results = []
    
    for db_config in databases_config:
        result = {
            'name': db_config['name'],
            'host': db_config['host'],
            'status': 'UNKNOWN',
            'processes': [],
            'error': None
        }
        
        try:
            username = os.environ.get('DB_USERNAME') or os.environ.get('SQLSERVER_USER')
            password = os.environ.get('DB_PASSWORD') or os.environ.get('SQLSERVER_PASSWORD')
            
            if not username or not password:
                result['status'] = 'ERROR'
                result['error'] = 'No SQL credentials available'
                results.append(result)
                continue
            
            try:
                import pymssql
            except ImportError:
                result['status'] = 'ERROR'
                result['error'] = 'pymssql not available'
                results.append(result)
                continue
            
            # Conectar y ejecutar sp_who2
            conn = pymssql.connect(
                server=db_config['host'],
                port=db_config.get('port', 1433),
                user=username,
                password=password,
                database=db_config.get('database', 'master'),
                timeout=15,
                login_timeout=10
            )
            
            cursor = conn.cursor(as_dict=True)
            cursor.execute("EXEC sp_who2 'active'")
            rows = cursor.fetchall()
            
            # Procesar resultados y ordenar por CPUTime descendente
            processes = []
            for row in rows:
                # Aplicar filtros solo si filter_system=True
                if filter_system:
                    # Filtrar procesos del sistema y procesos internos
                    status = str(row.get('Status', '')).strip().upper()
                    login = str(row.get('Login', '')).strip().lower()
                    command = str(row.get('Command', '')).strip().upper()
                    program = str(row.get('ProgramName', '')).strip().upper()
                    
                    # Excluir procesos BACKGROUND del sistema
                    if status == 'BACKGROUND':
                        continue
                    
                    # Excluir comandos del sistema
                    system_commands = [
                        'TASK MANAGER', 'SIGNAL HANDLER', 'TRACE QUEUE TASK',
                        'BRKR TASK', 'CHECKPOINT', 'LAZY WRITER', 'LOCK MONITOR',
                        'LOG WRITER', 'XE TIMER', 'XE DISPATCHER', 'SYSTEM_HEALTH_MONITOR',
                        'XIO_LEASE_RENEWAL_WORKER', 'RESOURCE MONITOR', 'PARALLEL REDO TASK',
                        'GHOST CLEANUP', 'DB STARTUP'
                    ]
                    if command in system_commands:
                        continue
                    
                    # Excluir usuarios del sistema (rdsa, rdsadmin, apibd_login)
                    system_users = ['rdsa', 'rdsadmin', 'apibd_login']
                    if login in system_users:
                        continue
                    
                    # Excluir procesos sleeping sin actividad significativa (0 CPU y bajo IO)
                    cpu_time_raw = row.get('CPUTime', '0')
                    disk_io = int(row.get('DiskIO', 0))
                    
                    # Si es sleeping, 0 CPU y menos de 100 IO, probablemente sea proceso inactivo
                    if status == 'SLEEPING':
                        if isinstance(cpu_time_raw, (int, float)):
                            cpu_ms = int(cpu_time_raw)
                            if cpu_ms == 0 and disk_io < 100:
                                continue
                        elif str(cpu_time_raw).strip() in ['0', '00:00:00', '0:0:0']:
                            if disk_io < 100:
                                continue
                
                # Extraer CPUTime y convertir a segundos para ordenar
                cpu_time_raw = row.get('CPUTime', '0')
                
                # Determinar si es milisegundos (número grande) o formato tiempo
                cpu_seconds = 0
                cpu_time_formatted = '00:00:00'
                
                if isinstance(cpu_time_raw, (int, float)):
                    # Es un número (milisegundos)
                    cpu_ms = int(cpu_time_raw)
                    cpu_seconds = cpu_ms // 1000
                    hours = cpu_seconds // 3600
                    minutes = (cpu_seconds % 3600) // 60
                    seconds = cpu_seconds % 60
                    cpu_time_formatted = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
                else:
                    # Es string, puede ser formato HH:MM:SS o milisegundos como string
                    cpu_time_str = str(cpu_time_raw).strip()
                    
                    if ':' in cpu_time_str:
                        # Formato HH:MM:SS o MM:SS
                        parts = cpu_time_str.split(':')
                        if len(parts) == 3:
                            cpu_seconds = int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
                            cpu_time_formatted = cpu_time_str
                        elif len(parts) == 2:
                            cpu_seconds = int(parts[0]) * 60 + int(parts[1])
                            cpu_time_formatted = f"00:{parts[0]}:{parts[1]}"
                    else:
                        # Asumir milisegundos como string
                        try:
                            cpu_ms = int(cpu_time_str)
                            cpu_seconds = cpu_ms // 1000
                            hours = cpu_seconds // 3600
                            minutes = (cpu_seconds % 3600) // 60
                            seconds = cpu_seconds % 60
                            cpu_time_formatted = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
                        except ValueError:
                            cpu_seconds = 0
                            cpu_time_formatted = '00:00:00'
                
                processes.append({
                    'SPID': row.get('SPID', ''),
                    'Status': row.get('Status', ''),
                    'Login': row.get('Login', ''),
                    'HostName': row.get('HostName', ''),
                    'BlkBy': row.get('BlkBy', ''),
                    'DBName': row.get('DBName', ''),
                    'Command': row.get('Command', ''),
                    'CPUTime': cpu_time_formatted,
                    'DiskIO': row.get('DiskIO', ''),
                    'LastBatch': row.get('LastBatch', ''),
                    'ProgramName': row.get('ProgramName', ''),
                    'cpu_seconds': cpu_seconds  # Para ordenar
                })
            
            # Ordenar por CPUTime descendente y tomar top 10
            processes.sort(key=lambda x: x['cpu_seconds'], reverse=True)
            top_10 = processes[:10]
            
            # Remover cpu_seconds del resultado final
            for proc in top_10:
                proc.pop('cpu_seconds', None)
            
            result['status'] = 'SUCCESS'
            result['processes'] = top_10
            result['total_processes'] = len(processes)
            result['filtered'] = filter_system
            
            cursor.close()
            conn.close()
            
            logger.info(f"sp_who2 executed successfully on {db_config['name']}: {len(processes)} active processes (filtered={filter_system})")
            
        except Exception as e:
            result['status'] = 'ERROR'
            result['error'] = str(e)
            logger.error(f"Error executing sp_who2 on {db_config['name']}: {str(e)}")
        
        results.append(result)
    
    return results


def execute_blocking_analysis_command(databases_config):
    """
    Ejecuta análisis de bloqueos activos en todas las instancias
    Retorna información de procesos bloqueadores y cantidad de procesos bloqueados
    """
    results = []
    
    for db_config in databases_config:
        result = {
            'name': db_config['name'],
            'host': db_config['host'],
            'status': 'UNKNOWN',
            'blockers': [],
            'error': None
        }
        
        try:
            username = os.environ.get('DB_USERNAME') or os.environ.get('SQLSERVER_USER')
            password = os.environ.get('DB_PASSWORD') or os.environ.get('SQLSERVER_PASSWORD')
            
            if not username or not password:
                result['status'] = 'ERROR'
                result['error'] = 'No SQL credentials available'
                results.append(result)
                continue
            
            try:
                import pymssql
            except ImportError:
                result['status'] = 'ERROR'
                result['error'] = 'pymssql not available'
                results.append(result)
                continue
            
            # Conectar y ejecutar query de análisis de bloqueos
            conn = pymssql.connect(
                server=db_config['host'],
                port=db_config.get('port', 1433),
                user=username,
                password=password,
                database=db_config.get('database', 'master'),
                timeout=15,
                login_timeout=10
            )
            
            cursor = conn.cursor(as_dict=True)
            cursor.execute("""
                SELECT
                    b.blocking_session_id AS BlockerSessionID,
                    COUNT(*) AS BlockedCount,
                    MAX(bs.login_name) AS BlockerLogin,
                    MAX(bs.host_name) AS BlockerHost,
                    MAX(bs.program_name) AS BlockerApp,
                    MAX(b.blocking_time_ms) AS MaxBlockingMillis
                FROM (
                    SELECT session_id, blocking_session_id, DATEDIFF(ms, r.start_time, GETDATE()) AS blocking_time_ms
                    FROM sys.dm_exec_requests r
                    WHERE blocking_session_id <> 0
                ) b
                LEFT JOIN sys.dm_exec_sessions bs ON b.blocking_session_id = bs.session_id
                GROUP BY b.blocking_session_id
                ORDER BY BlockedCount DESC
            """)
            rows = cursor.fetchall()
            
            blockers = []
            for row in rows:
                # Convertir MaxBlockingMillis a formato legible
                max_ms = int(row.get('MaxBlockingMillis', 0) or 0)
                max_seconds = max_ms // 1000
                hours = max_seconds // 3600
                minutes = (max_seconds % 3600) // 60
                seconds = max_seconds % 60
                blocking_time_formatted = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
                
                blockers.append({
                    'BlockerSessionID': row.get('BlockerSessionID', 'N/A'),
                    'BlockedCount': row.get('BlockedCount', 0),
                    'BlockerLogin': row.get('BlockerLogin', 'N/A'),
                    'BlockerHost': row.get('BlockerHost', 'N/A'),
                    'BlockerApp': row.get('BlockerApp', 'N/A'),
                    'MaxBlockingTime': blocking_time_formatted
                })
            
            result['status'] = 'SUCCESS'
            result['blockers'] = blockers
            result['total_blockers'] = len(blockers)
            
            cursor.close()
            conn.close()
            
            logger.info(f"Blocking analysis executed successfully on {db_config['name']}: {len(blockers)} blocking sessions found")
            
        except Exception as e:
            result['status'] = 'ERROR'
            result['error'] = str(e)
            logger.error(f"Error executing blocking analysis on {db_config['name']}: {str(e)}")
        
        results.append(result)
    
    return results


def execute_locks_command(databases_config):
    """
    Ejecuta análisis de locks activos en todas las instancias
    Retorna información de locks agrupados por base de datos, objeto y tipo
    """
    results = []
    
    for db_config in databases_config:
        result = {
            'name': db_config['name'],
            'host': db_config['host'],
            'status': 'UNKNOWN',
            'locks': [],
            'error': None
        }
        
        try:
            username = os.environ.get('DB_USERNAME') or os.environ.get('SQLSERVER_USER')
            password = os.environ.get('DB_PASSWORD') or os.environ.get('SQLSERVER_PASSWORD')
            
            if not username or not password:
                result['status'] = 'ERROR'
                result['error'] = 'No SQL credentials available'
                results.append(result)
                continue
            
            try:
                import pymssql
            except ImportError:
                result['status'] = 'ERROR'
                result['error'] = 'pymssql not available'
                results.append(result)
                continue
            
            # Conectar y ejecutar query de análisis de locks
            conn = pymssql.connect(
                server=db_config['host'],
                port=db_config.get('port', 1433),
                user=username,
                password=password,
                database=db_config.get('database', 'master'),
                timeout=15,
                login_timeout=10
            )
            
            cursor = conn.cursor(as_dict=True)
            cursor.execute("""
                SELECT
                    DB_NAME(r.resource_database_id) AS BaseDatos,
                    OBJECT_SCHEMA_NAME(p.object_id, r.resource_database_id) AS SchemaName,
                    OBJECT_NAME(p.object_id, r.resource_database_id) AS ObjectName,
                    r.resource_type,
                    r.resource_subtype,
                    r.request_mode,
                    COUNT(*) AS LockCount
                FROM sys.dm_tran_locks r
                LEFT JOIN sys.partitions p ON r.resource_associated_entity_id = p.hobt_id
                GROUP BY
                    r.resource_database_id,
                    p.object_id,
                    r.resource_type,
                    r.resource_subtype,
                    r.request_mode
                ORDER BY LockCount DESC
            """)
            rows = cursor.fetchall()
            
            locks = []
            for row in rows:
                locks.append({
                    'BaseDatos': row.get('BaseDatos', 'N/A'),
                    'SchemaName': row.get('SchemaName', 'N/A'),
                    'ObjectName': row.get('ObjectName', 'N/A'),
                    'ResourceType': row.get('resource_type', 'N/A'),
                    'ResourceSubtype': row.get('resource_subtype', ''),
                    'RequestMode': row.get('request_mode', 'N/A'),
                    'LockCount': row.get('LockCount', 0)
                })
            
            result['status'] = 'SUCCESS'
            result['locks'] = locks[:20]  # Top 20 locks
            result['total_locks'] = len(locks)
            
            cursor.close()
            conn.close()
            
            logger.info(f"Locks analysis executed successfully on {db_config['name']}: {len(locks)} lock groups found")
            
        except Exception as e:
            result['status'] = 'ERROR'
            result['error'] = str(e)
            logger.error(f"Error executing locks analysis on {db_config['name']}: {str(e)}")
        
        results.append(result)
    
    return results


def execute_top_cpu_queries_command(databases_config):
    """
    Ejecuta análisis de queries con mayor consumo de CPU en todas las instancias
    Retorna top 10 queries ordenadas por total_worker_time (CPU time)
    """
    results = []
    
    for db_config in databases_config:
        result = {
            'name': db_config['name'],
            'host': db_config['host'],
            'status': 'UNKNOWN',
            'queries': [],
            'error': None
        }
        
        try:
            username = os.environ.get('DB_USERNAME') or os.environ.get('SQLSERVER_USER')
            password = os.environ.get('DB_PASSWORD') or os.environ.get('SQLSERVER_PASSWORD')
            
            if not username or not password:
                result['status'] = 'ERROR'
                result['error'] = 'No SQL credentials available'
                results.append(result)
                continue
            
            try:
                import pymssql
            except ImportError:
                result['status'] = 'ERROR'
                result['error'] = 'pymssql not available'
                results.append(result)
                continue
            
            # Conectar y ejecutar query de análisis de CPU
            conn = pymssql.connect(
                server=db_config['host'],
                port=db_config.get('port', 1433),
                user=username,
                password=password,
                database=db_config.get('database', 'master'),
                timeout=15,
                login_timeout=10
            )
            
            cursor = conn.cursor(as_dict=True)
            cursor.execute("""
                SELECT TOP 10
                    qs.total_worker_time                 AS TotalWorkerMicrosec,
                    qs.total_worker_time/1000.0          AS TotalWorkerMs,
                    qs.execution_count                   AS ExecCount,
                    (qs.total_worker_time / qs.execution_count) AS AvgWorkerMicrosec,
                    (qs.total_worker_time / qs.execution_count)/1000.0 AS AvgWorkerMs,
                    qs.total_elapsed_time/1000.0         AS TotalElapsedMs,
                    (qs.total_elapsed_time/qs.execution_count)/1000.0 AS AvgElapsedMs,
                    qs.total_logical_reads,
                    qs.total_physical_reads,
                    qs.total_logical_writes,
                    DB_NAME(st.dbid)                     AS DatabaseName,
                    SUBSTRING(st.text,1,2000)            AS QueryText,
                    qs.plan_handle
                FROM sys.dm_exec_query_stats qs
                CROSS APPLY sys.dm_exec_sql_text(qs.sql_handle) st
                ORDER BY qs.total_worker_time DESC
            """)
            rows = cursor.fetchall()
            
            queries = []
            for row in rows:
                # Convertir microsegundos a formato legible (segundos)
                total_worker_ms = float(row.get('TotalWorkerMs', 0) or 0)
                total_worker_sec = total_worker_ms / 1000.0
                
                avg_worker_ms = float(row.get('AvgWorkerMs', 0) or 0)
                avg_elapsed_ms = float(row.get('AvgElapsedMs', 0) or 0)
                
                # Limpiar query text (remover saltos de línea y espacios extra)
                query_text = str(row.get('QueryText', '') or '').strip()
                query_text = ' '.join(query_text.split())  # Normalizar espacios
                
                queries.append({
                    'TotalWorkerSec': round(total_worker_sec, 2),
                    'TotalWorkerMs': round(total_worker_ms, 2),
                    'ExecCount': row.get('ExecCount', 0),
                    'AvgWorkerMs': round(avg_worker_ms, 2),
                    'AvgElapsedMs': round(avg_elapsed_ms, 2),
                    'TotalLogicalReads': row.get('total_logical_reads', 0),
                    'TotalPhysicalReads': row.get('total_physical_reads', 0),
                    'TotalLogicalWrites': row.get('total_logical_writes', 0),
                    'DatabaseName': row.get('DatabaseName', 'N/A'),
                    'QueryText': query_text[:200] if query_text else 'N/A',  # Limitar a 200 chars para móviles
                    'PlanHandle': row.get('plan_handle', 'N/A')
                })
            
            result['status'] = 'SUCCESS'
            result['queries'] = queries
            result['total_queries'] = len(queries)
            
            cursor.close()
            conn.close()
            
            logger.info(f"Top CPU queries executed successfully on {db_config['name']}: {len(queries)} queries found")
            
        except Exception as e:
            result['status'] = 'ERROR'
            result['error'] = str(e)
            logger.error(f"Error executing top CPU queries on {db_config['name']}: {str(e)}")
        
        results.append(result)
    
    return results


def execute_top_reads_queries_command(databases_config):
    """
    Ejecuta análisis de queries con mayor número de lecturas lógicas en todas las instancias
    Retorna top 10 queries ordenadas por total_logical_reads
    """
    results = []
    
    for db_config in databases_config:
        result = {
            'name': db_config['name'],
            'host': db_config['host'],
            'status': 'UNKNOWN',
            'queries': [],
            'error': None
        }
        
        try:
            username = os.environ.get('DB_USERNAME') or os.environ.get('SQLSERVER_USER')
            password = os.environ.get('DB_PASSWORD') or os.environ.get('SQLSERVER_PASSWORD')
            
            if not username or not password:
                result['status'] = 'ERROR'
                result['error'] = 'No SQL credentials available'
                results.append(result)
                continue
            
            try:
                import pymssql
            except ImportError:
                result['status'] = 'ERROR'
                result['error'] = 'pymssql not available'
                results.append(result)
                continue
            
            # Conectar y ejecutar query de análisis de lecturas
            conn = pymssql.connect(
                server=db_config['host'],
                port=db_config.get('port', 1433),
                user=username,
                password=password,
                database=db_config.get('database', 'master'),
                timeout=15,
                login_timeout=10
            )
            
            cursor = conn.cursor(as_dict=True)
            cursor.execute("""
                SELECT TOP 10
                    qs.total_logical_reads               AS TotalLogicalReads,
                    qs.execution_count                   AS ExecCount,
                    (qs.total_logical_reads / qs.execution_count) AS AvgLogicalReadsPerExec,
                    qs.total_worker_time/1000.0          AS TotalWorkerMs,
                    qs.total_elapsed_time/1000.0         AS TotalElapsedMs,
                    qs.total_physical_reads,
                    qs.total_logical_writes,
                    DB_NAME(st.dbid)                     AS DatabaseName,
                    SUBSTRING(st.text,1,2000)            AS QueryText,
                    qs.plan_handle
                FROM sys.dm_exec_query_stats qs
                CROSS APPLY sys.dm_exec_sql_text(qs.sql_handle) st
                ORDER BY qs.total_logical_reads DESC
            """)
            rows = cursor.fetchall()
            
            queries = []
            for row in rows:
                # Formatear valores
                total_logical_reads = int(row.get('TotalLogicalReads', 0) or 0)
                exec_count = int(row.get('ExecCount', 0) or 0)
                avg_reads = int(row.get('AvgLogicalReadsPerExec', 0) or 0)
                total_worker_ms = float(row.get('TotalWorkerMs', 0) or 0)
                total_physical_reads = int(row.get('total_physical_reads', 0) or 0)
                total_logical_writes = int(row.get('total_logical_writes', 0) or 0)
                
                # Limpiar query text (remover saltos de línea y espacios extra)
                query_text = str(row.get('QueryText', '') or '').strip()
                query_text = ' '.join(query_text.split())  # Normalizar espacios
                
                queries.append({
                    'TotalLogicalReads': total_logical_reads,
                    'ExecCount': exec_count,
                    'AvgLogicalReadsPerExec': avg_reads,
                    'TotalWorkerMs': round(total_worker_ms, 2),
                    'TotalPhysicalReads': total_physical_reads,
                    'TotalLogicalWrites': total_logical_writes,
                    'DatabaseName': row.get('DatabaseName', 'N/A'),
                    'QueryText': query_text[:200] if query_text else 'N/A',  # Limitar a 200 chars
                    'PlanHandle': row.get('plan_handle', 'N/A')
                })
            
            result['status'] = 'SUCCESS'
            result['queries'] = queries
            result['total_queries'] = len(queries)
            
            cursor.close()
            conn.close()
            
            logger.info(f"Top reads queries executed successfully on {db_config['name']}: {len(queries)} queries found")
            
        except Exception as e:
            result['status'] = 'ERROR'
            result['error'] = str(e)
            logger.error(f"Error executing top reads queries on {db_config['name']}: {str(e)}")
        
        results.append(result)
    
    return results


def execute_top_writes_queries_command(databases_config):
    """
    Ejecuta análisis de queries con mayor número de escrituras lógicas en todas las instancias
    Retorna top 10 queries ordenadas por total_logical_writes
    """
    results = []
    
    for db_config in databases_config:
        result = {
            'name': db_config['name'],
            'host': db_config['host'],
            'status': 'UNKNOWN',
            'queries': [],
            'er'
            'r': None
        }
        
        try:
            username = os.environ.get('DB_USERNAME') or os.environ.get('SQLSERVER_USER')
            password = os.environ.get('DB_PASSWORD') or os.environ.get('SQLSERVER_PASSWORD')
            
            if not username or not password:
                result['status'] = 'ERROR'
                result['error'] = 'No SQL credentials available'
                results.append(result)
                continue
            
            try:
                import pymssql
            except ImportError:
                result['status'] = 'ERROR'
                result['error'] = 'pymssql not available'
                results.append(result)
                continue
            
            # Conectar y ejecutar query de análisis de escrituras
            conn = pymssql.connect(
                server=db_config['host'],
                port=db_config.get('port', 1433),
                user=username,
                password=password,
                database=db_config.get('database', 'master'),
                timeout=15,
                login_timeout=10
            )
            
            cursor = conn.cursor(as_dict=True)
            cursor.execute("""
                SELECT TOP 10
                    qs.total_logical_writes              AS TotalLogicalWrites,
                    qs.execution_count                   AS ExecCount,
                    (qs.total_logical_writes / qs.execution_count) AS AvgWritesPerExec,
                    qs.total_worker_time/1000.0          AS TotalWorkerMs,
                    qs.total_elapsed_time/1000.0         AS TotalElapsedMs,
                    qs.total_logical_reads,
                    qs.total_physical_reads,
                    DB_NAME(st.dbid)                     AS DatabaseName,
                    SUBSTRING(st.text,1,2000)            AS QueryText,
                    qs.plan_handle
                FROM sys.dm_exec_query_stats qs
                CROSS APPLY sys.dm_exec_sql_text(qs.sql_handle) st
                ORDER BY qs.total_logical_writes DESC
            """)
            rows = cursor.fetchall()
            
            queries = []
            for row in rows:
                # Formatear valores
                total_logical_writes = int(row.get('TotalLogicalWrites', 0) or 0)
                exec_count = int(row.get('ExecCount', 0) or 0)
                avg_writes = int(row.get('AvgWritesPerExec', 0) or 0)
                total_worker_ms = float(row.get('TotalWorkerMs', 0) or 0)
                total_logical_reads = int(row.get('total_logical_reads', 0) or 0)
                total_physical_reads = int(row.get('total_physical_reads', 0) or 0)
                
                # Limpiar query text (remover saltos de línea y espacios extra)
                query_text = str(row.get('QueryText', '') or '').strip()
                query_text = ' '.join(query_text.split())  # Normalizar espacios
                
                queries.append({
                    'TotalLogicalWrites': total_logical_writes,
                    'ExecCount': exec_count,
                    'AvgWritesPerExec': avg_writes,
                    'TotalWorkerMs': round(total_worker_ms, 2),
                    'TotalLogicalReads': total_logical_reads,
                    'TotalPhysicalReads': total_physical_reads,
                    'DatabaseName': row.get('DatabaseName', 'N/A'),
                    'QueryText': query_text[:200] if query_text else 'N/A',  # Limitar a 200 chars
                    'PlanHandle': row.get('plan_handle', 'N/A')
                })
            
            result['status'] = 'SUCCESS'
            result['queries'] = queries
            result['total_queries'] = len(queries)
            
            cursor.close()
            conn.close()
            
            logger.info(f"Top writes queries executed successfully on {db_config['name']}: {len(queries)} queries found")
            
        except Exception as e:
            result['status'] = 'ERROR'
            result['error'] = str(e)
            logger.error(f"Error executing top writes queries on {db_config['name']}: {str(e)}")
        
        results.append(result)
    
    return results


def format_blocking_analysis_response(results):
    """
    Formatea los resultados de análisis de bloqueos para Slack (versión compacta para móviles)
    """
    timestamp = datetime.now().strftime("%H:%M:%S")
    
    message_parts = [
        f"🔒 *Análisis de Bloqueos Activos* ({timestamp})",
        f"Comando: `@ApiDB /bloqueos_activos`",
        ""
    ]
    
    total_blockers = 0
    total_blocked = 0
    
    for result in results:
        if result['status'] == 'ERROR':
            message_parts.append(f"❌ *{result['name']}*")
            message_parts.append(f"└ Error: {result['error']}")
            message_parts.append("")
        elif result['status'] == 'SUCCESS':
            blockers = result['blockers']
            
            if not blockers:
                message_parts.append(f"✅ *{result['name']}*")
                message_parts.append(f"└ Sin bloqueos activos")
                message_parts.append("")
            else:
                total_blockers += len(blockers)
                total_blocked += sum(b['BlockedCount'] for b in blockers)
                
                message_parts.append(f"⚠️ *{result['name']}* ({len(blockers)} bloqueadores):")
                
                for i, blocker in enumerate(blockers, 1):
                    spid = str(blocker.get('BlockerSessionID', 'N/A')).strip()
                    blocked_count = blocker.get('BlockedCount', 0)
                    login = str(blocker.get('BlockerLogin', 'N/A')).strip()
                    blocking_time = blocker.get('MaxBlockingTime', '00:00:00')
                    app = str(blocker.get('BlockerApp', 'N/A')).strip()
                    
                    # Formato móvil-friendly: 2 líneas por bloqueador
                    message_parts.append(f"   {i}. SPID:`{spid}` | Bloqueando:`{blocked_count}` procesos")
                    message_parts.append(f"      User:`{login}` | Tiempo:`{blocking_time}`")
                    
                    # Agregar app solo si no es N/A y no está vacío
                    if app and app != 'N/A' and app.strip():
                        message_parts.append(f"      App:`{app}`")
                
                message_parts.append("")
    
    # Resumen global
    if total_blockers > 0:
        message_parts.append(f"📊 *Resumen:* {total_blockers} bloqueadores afectando {total_blocked} procesos")
    
    message_parts.append("💡 Tip: `@ApiDB /menu` para ver más comandos")
    
    return "\n".join(message_parts)


def format_locks_response(results):
    """
    Formatea los resultados de análisis de locks para Slack (versión compacta para móviles)
    """
    timestamp = datetime.now().strftime("%H:%M:%S")
    
    message_parts = [
        f"🔐 *Análisis de Locks Activos* ({timestamp})",
        f"Comando: `@ApiDB /locks`",
        ""
    ]
    
    total_lock_groups = 0
    total_locks = 0
    
    for result in results:
        if result['status'] == 'ERROR':
            message_parts.append(f"❌ *{result['name']}*")
            message_parts.append(f"└ Error: {result['error']}")
            message_parts.append("")
        elif result['status'] == 'SUCCESS':
            locks = result['locks']
            total_count = result.get('total_locks', 0)
            
            if not locks:
                message_parts.append(f"✅ *{result['name']}*")
                message_parts.append(f"└ Sin locks activos")
                message_parts.append("")
            else:
                total_lock_groups += len(locks)
                total_locks += sum(lock['LockCount'] for lock in locks)
                
                showing = min(len(locks), 20)
                message_parts.append(f"📊 *{result['name']}* ({total_count} grupos de locks, mostrando top {showing}):")
                
                for i, lock in enumerate(locks[:10], 1):  # Mostrar solo top 10 en Slack para móviles
                    db = str(lock.get('BaseDatos', 'N/A')).strip()
                    schema = str(lock.get('SchemaName', 'N/A')).strip()
                    obj = str(lock.get('ObjectName', 'N/A')).strip()
                    resource_type = str(lock.get('ResourceType', 'N/A')).strip()
                    request_mode = str(lock.get('RequestMode', 'N/A')).strip()
                    lock_count = lock.get('LockCount', 0)
                    
                    # Formatear objeto (schema.object o solo tipo si no hay objeto)
                    if obj and obj != 'N/A' and obj != 'None':
                        object_display = f"{schema}.{obj}" if schema and schema != 'N/A' else obj
                    else:
                        object_display = f"[{resource_type}]"
                    
                    # Formato móvil-friendly: 2 líneas por lock group
                    message_parts.append(f"   {i}. DB:`{db}` | Obj:`{object_display}`")
                    message_parts.append(f"      Type:`{resource_type}` | Mode:`{request_mode}` | Count:`{lock_count}`")
                
                if total_count > 10:
                    message_parts.append(f"   ... y {total_count - 10} grupos más")
                
                message_parts.append("")
    
    # Resumen global
    if total_locks > 0:
        message_parts.append(f"📈 *Resumen:* {total_lock_groups} grupos de locks, {total_locks} locks totales")
    
    message_parts.append("💡 Tip: `@ApiDB /menu` para ver más comandos")
    
    return "\n".join(message_parts)


def format_top_cpu_queries_response(results):
    """
    Formatea los resultados de queries con mayor consumo de CPU para Slack (versión compacta para móviles)
    """
    timestamp = datetime.now().strftime("%H:%M:%S")
    
    message_parts = [
        f"⚡ *Top 10 Queries Mayor Consumo CPU* ({timestamp})",
        f"Comando: `@ApiDB /mayor_consumo`",
        ""
    ]
    
    total_queries = 0
    total_cpu_time = 0.0
    
    for result in results:
        if result['status'] == 'ERROR':
            message_parts.append(f"❌ *{result['name']}*")
            message_parts.append(f"└ Error: {result['error']}")
            message_parts.append("")
        elif result['status'] == 'SUCCESS':
            queries = result['queries']
            
            if not queries:
                message_parts.append(f"✅ *{result['name']}*")
                message_parts.append(f"└ Sin queries en caché")
                message_parts.append("")
            else:
                total_queries += len(queries)
                total_cpu_time += sum(q['TotalWorkerSec'] for q in queries)
                
                message_parts.append(f"🔥 *{result['name']}* ({len(queries)} queries):")
                
                for i, query in enumerate(queries, 1):
                    total_worker_sec = query.get('TotalWorkerSec', 0)
                    exec_count = query.get('ExecCount', 0)
                    avg_worker_ms = query.get('AvgWorkerMs', 0)
                    db_name = str(query.get('DatabaseName', 'N/A')).strip()
                    query_text = str(query.get('QueryText', 'N/A')).strip()
                    logical_reads = query.get('TotalLogicalReads', 0)
                    
                    # Formato móvil-friendly: 3 líneas por query
                    # Línea 1: Ranking y CPU total
                    message_parts.append(f"   {i}. CPU Total:`{total_worker_sec}s` | Execs:`{exec_count}` | Avg:`{avg_worker_ms}ms`")
                    
                    # Línea 2: Base de datos y lecturas
                    message_parts.append(f"      DB:`{db_name}` | Reads:`{logical_reads:,}`")
                    
                    # Línea 3: Query text (truncado)
                    if len(query_text) > 80:
                        query_preview = query_text[:80] + "..."
                    else:
                        query_preview = query_text
                    message_parts.append(f"      Query: `{query_preview}`")
                
                message_parts.append("")
    
    # Resumen global
    if total_queries > 0:
        message_parts.append(f"📊 *Resumen:* {total_queries} queries analizadas, {round(total_cpu_time, 2)}s CPU total acumulado")
    
    message_parts.append("💡 Tip: `@ApiDB /menu` para ver más comandos")
    
    return "\n".join(message_parts)


def format_top_reads_queries_response(results):
    """
    Formatea los resultados de queries con mayor número de lecturas para Slack (versión compacta para móviles)
    """
    timestamp = datetime.now().strftime("%H:%M:%S")
    
    message_parts = [
        f"📖 *Top 10 Queries Mayor Lecturas Lógicas* ({timestamp})",
        f"Comando: `@ApiDB /reads`",
        ""
    ]
    
    total_queries = 0
    total_reads = 0
    
    for result in results:
        if result['status'] == 'ERROR':
            message_parts.append(f"❌ *{result['name']}*")
            message_parts.append(f"└ Error: {result['error']}")
            message_parts.append("")
        elif result['status'] == 'SUCCESS':
            queries = result['queries']
            
            if not queries:
                message_parts.append(f"✅ *{result['name']}*")
                message_parts.append(f"└ Sin queries en caché")
                message_parts.append("")
            else:
                total_queries += len(queries)
                total_reads += sum(q['TotalLogicalReads'] for q in queries)
                
                message_parts.append(f"📚 *{result['name']}* ({len(queries)} queries):")
                
                for i, query in enumerate(queries, 1):
                    total_logical_reads = query.get('TotalLogicalReads', 0)
                    exec_count = query.get('ExecCount', 0)
                    avg_reads = query.get('AvgLogicalReadsPerExec', 0)
                    db_name = str(query.get('DatabaseName', 'N/A')).strip()
                    query_text = str(query.get('QueryText', 'N/A')).strip()
                    physical_reads = query.get('TotalPhysicalReads', 0)
                    
                    # Formato móvil-friendly: 3 líneas por query
                    # Línea 1: Ranking y lecturas totales
                    message_parts.append(f"   {i}. Reads:`{total_logical_reads:,}` | Execs:`{exec_count}` | Avg:`{avg_reads:,}`")
                    
                    # Línea 2: Base de datos y lecturas físicas
                    message_parts.append(f"      DB:`{db_name}` | Physical:`{physical_reads:,}`")
                    
                    # Línea 3: Query text (truncado)
                    if len(query_text) > 80:
                        query_preview = query_text[:80] + "..."
                    else:
                        query_preview = query_text
                    message_parts.append(f"      Query: `{query_preview}`")
                
                message_parts.append("")
    
    # Resumen global
    if total_queries > 0:
        message_parts.append(f"📊 *Resumen:* {total_queries} queries analizadas, {total_reads:,} lecturas lógicas totales")
    
    message_parts.append("💡 Tip: `@ApiDB /menu` para ver más comandos")
    
    return "\n".join(message_parts)


def format_top_writes_queries_response(results):
    """
    Formatea los resultados de queries con mayor número de escrituras para Slack (versión compacta para móviles)
    """
    timestamp = datetime.now().strftime("%H:%M:%S")
    
    message_parts = [
        f"✍️ *Top 10 Queries Mayor Escrituras Lógicas* ({timestamp})",
        f"Comando: `@ApiDB /writes`",
        ""
    ]
    
    total_queries = 0
    total_writes = 0
    
    for result in results:
        if result['status'] == 'ERROR':
            message_parts.append(f"❌ *{result['name']}*")
            message_parts.append(f"└ Error: {result['error']}")
            message_parts.append("")
        elif result['status'] == 'SUCCESS':
            queries = result['queries']
            
            if not queries:
                message_parts.append(f"✅ *{result['name']}*")
                message_parts.append(f"└ Sin queries en caché")
                message_parts.append("")
            else:
                total_queries += len(queries)
                total_writes += sum(q['TotalLogicalWrites'] for q in queries)
                
                message_parts.append(f"📝 *{result['name']}* ({len(queries)} queries):")
                
                for i, query in enumerate(queries, 1):
                    total_logical_writes = query.get('TotalLogicalWrites', 0)
                    exec_count = query.get('ExecCount', 0)
                    avg_writes = query.get('AvgWritesPerExec', 0)
                    db_name = str(query.get('DatabaseName', 'N/A')).strip()
                    query_text = str(query.get('QueryText', 'N/A')).strip()
                    logical_reads = query.get('TotalLogicalReads', 0)
                    
                    # Formato móvil-friendly: 3 líneas por query
                    # Línea 1: Ranking y escrituras totales
                    message_parts.append(f"   {i}. Writes:`{total_logical_writes:,}` | Execs:`{exec_count}` | Avg:`{avg_writes:,}`")
                    
                    # Línea 2: Base de datos y lecturas
                    message_parts.append(f"      DB:`{db_name}` | Reads:`{logical_reads:,}`")
                    
                    # Línea 3: Query text (truncado)
                    if len(query_text) > 80:
                        query_preview = query_text[:80] + "..."
                    else:
                        query_preview = query_text
                    message_parts.append(f"      Query: `{query_preview}`")
                
                message_parts.append("")
    
    # Resumen global
    if total_queries > 0:
        message_parts.append(f"📊 *Resumen:* {total_queries} queries analizadas, {total_writes:,} escrituras lógicas totales")
    
    message_parts.append("💡 Tip: `@ApiDB /menu` para ver más comandos")
    
    return "\n".join(message_parts)


def format_sp_who2_response(results, filtered=True):
    """
    Formatea los resultados de sp_who2 para Slack (versión compacta para móviles)
    
    Args:
        results: Lista de resultados de sp_who2
        filtered: Si True, indica que se filtraron procesos del sistema
    """
    timestamp = datetime.now().strftime("%H:%M:%S")
    command_used = "/sp_who2" if filtered else "/sp_who2_all"
    
    message_parts = [
        f"🔍 *Procesos Activos* ({timestamp})",
        f"Comando: `@ApiDB {command_used}`",
        ""
    ]
    
    for result in results:
        if result['status'] == 'ERROR':
            message_parts.append(f"❌ *{result['name']}*")
            message_parts.append(f"└ Error: {result['error']}")
            message_parts.append("")
        elif result['status'] == 'SUCCESS':
            total = result.get('total_processes', 0)
            processes = result['processes']
            
            if not processes:
                no_process_msg = "Sin procesos de usuario" if filtered else "Sin procesos activos"
                message_parts.append(f"✅ *{result['name']}*")
                message_parts.append(f"└ {no_process_msg}")
                message_parts.append("")
            else:
                message_parts.append(f"📂 *{result['name']}* ({total} procesos):")
                
                for i, proc in enumerate(processes, 1):
                    spid = str(proc.get('SPID', 'N/A')).strip()
                    status = str(proc.get('Status', 'N/A')).strip()
                    login = str(proc.get('Login', 'N/A')).strip()
                    db = str(proc.get('DBName', 'N/A')).strip()
                    if db.lower() == 'none':
                        db = '-'
                    cpu = proc.get('CPUTime', '00:00:00')
                    blkby = str(proc.get('BlkBy', '.')).strip()
                    
                    # Formato móvil-friendly: separar en 2 líneas por proceso
                    message_parts.append(f"   {i}. SPID:`{spid}` | CPU:`{cpu}` | DB:`{db}`")
                    
                    # Solo mostrar bloqueo si existe
                    if blkby and blkby != '.' and blkby != '-':
                        message_parts.append(f"      User:`{login}` | {status} | 🔒 Bloqueado por:{blkby}")
                    else:
                        message_parts.append(f"      User:`{login}` | {status}")
                
                message_parts.append("")
    
    message_parts.append("💡 Tip: `@ApiDB /menu` para ver más comandos")
    
    return "\n".join(message_parts)


def create_help_menu():
    """
    Crea el menú de ayuda con todos los comandos disponibles (versión compacta para móviles)
    """
    menu_parts = [
        "📚 *MENÚ @ApiDB Bot*",
        "",
        "*Comandos disponibles:*",
        "",
        "`@ApiDB`",
        "└ Chequeo de salud de todas las BDs",
        "└ Muestra: Conexiones, CPU, memoria, locks",
        "",
        "`@ApiDB /sp_who2`",
        "└ Top 10 procesos activos (filtrado)",
        "└ Excluye procesos del sistema",
        "",
        "`@ApiDB /sp_who2_all`",
        "└ Top 10 procesos activos (sin filtros)",
        "└ Incluye todos los procesos del sistema",
        "",
        "`@ApiDB /bloqueos_activos`",
        "└ Análisis de bloqueos en tiempo real",
        "└ Muestra procesos bloqueadores y su impacto",
        "",
        "`@ApiDB /locks`",
        "└ Análisis de locks por BD y objeto",
        "└ Muestra top 20 grupos de locks ordenados",
        "",
        "`@ApiDB /mayor_consumo`",
        "└ Top 10 queries con mayor consumo de CPU",
        "└ Ordenadas por tiempo total de CPU",
        "",
        "`@ApiDB /reads`",
        "└ Top 10 queries con más lecturas lógicas",
        "└ Ordenadas por total_logical_reads",
        "",
        "`@ApiDB /writes`",
        "└ Top 10 queries con más escrituras lógicas",
        "└ Ordenadas por total_logical_writes",
        "",
        "`@ApiDB /menu`",
        "└ Muestra este menú de ayuda",
        "",
        "💡 Estados: 🟢 OK | 🟡 WARNING | 🔴 CRITICAL"
    ]
    
    return "\n".join(menu_parts)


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
    return f"❌ *@ApiDB Error (v3)*\n🕐 {timestamp}\n📝 {error}"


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

"""
微服务相关API
提供微服务的增删改查功能
"""

import json
import math
import time
from uuid import uuid4
from datetime import datetime, timezone
from pathlib import Path
from flask import current_app, request, send_file
from flask_restx import Namespace, Resource, fields
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

from app.services.service_service import ServiceServiceError, service_service
from app.services.user_service_relation_service import UserServiceRelationError, user_service_relation_service
from app.services.service_sale_service import ServiceSaleError, service_sale_service
from app.services.audit_service import audit_service
from app.utils.auth_utils import get_request_user
from app.services.clinical_algorithm import ClinicalAlgorithmError, compare_reference_output, configure_artifact, describe_parameters, get_artifact, validate_input, validate_output, validate_units, run_isolated, verify_artifact_code
from app.models.service.algorithm_artifact import AlgorithmArtifact
from app.models.service.algorithm_run import AlgorithmRun
from app.models.service.service import Service
from app.models.user_service_relation import UserServiceRelation

# 创建命名空间
api = Namespace("services", description="微服务管理API")

# 定义规范评分模型
norm_model = api.model(
    "Norm",
    {
        "key": fields.String(description="规范类型"),
        "score": fields.Integer(description="评分"),
        "platformChecked": fields.Integer(description="是否经过平台检测：0-否，1-是", default=0)
    }
)

# 定义来源信息模型
source_model = api.model(
    "Source",
    {
        "popoverTitle": fields.String(description="弹出框标题"),
        "companyName": fields.String(description="公司名称"),
        "companyAddress": fields.String(description="公司地址"),
        "companyContact": fields.String(description="公司联系方式"),
        "companyIntroduce": fields.String(description="公司介绍"),
        "msIntroduce": fields.String(description="微服务介绍"),
        "companyScore": fields.Integer(description="公司评分"),
        "msScore": fields.Integer(description="微服务评分")
    }
)

# 定义API参数模型
api_parameter_model = api.model(
    "ApiParameter",
    {
        "name": fields.String(description="参数名称"),
        "type": fields.String(description="参数类型"),
        "des": fields.String(description="参数描述")
    }
)

# 定义MCP工具模型
tool_model = api.model(
    "Tool",
    {
        "id": fields.String(description="工具ID"),
        "name": fields.String(description="工具名称"),
        "description": fields.String(description="工具描述")
    }
)

# 定义API模型
api_model = api.model(
    "Api",
    {
        "name": fields.String(description="API名称"),
        "url": fields.String(description="API地址"),
        "method": fields.String(description="请求方法"),
        "des": fields.String(description="API描述"),
        "parameterType": fields.Integer(description="参数类型"),
        "responseType": fields.Integer(description="响应类型"),
        "isFake": fields.Boolean(description="是否为模拟数据"),
        "response": fields.Raw(description="模拟响应数据"),
        "responseFileName": fields.String(description="响应文件名"),
        "parameters": fields.List(fields.Nested(api_parameter_model), description="API参数"),
        # 元应用专用字段
        "subtitle": fields.String(description="元应用副标题(元应用专用)"),
        "services": fields.List(fields.String, description="元应用使用的服务ID列表(元应用专用)"),
        "inputName": fields.String(description="输入名称(元应用专用)"),
        "outputName": fields.String(description="输出名称(元应用专用)"),
        "outputVisualization": fields.Boolean(description="是否可视化输出(元应用专用)"),
        "submitButtonText": fields.String(description="提交按钮文本(元应用专用)"),
        "simulationBuildId": fields.String(description="仿真构建ID(元应用专用)"),
        "metaAppArtifactId": fields.String(description="Artifact ID(元应用专用)"),
        "metaAppArtifactHash": fields.String(description="Artifact哈希(元应用专用)"),
        "metaAppArtifact": fields.Raw(description="Artifact正文(元应用专用)"),
        "runMode": fields.String(description="运行模式(元应用专用)"),
        "runtimeSpec": fields.Raw(description="运行环境预留配置(元应用专用)"),
        # MCP专用字段
        "tools": fields.List(fields.Raw, description="MCP工具列表(MCP专用)"),
        "exampleMsg": fields.Raw(description="示例消息(MCP专用)")
    }
)

# 定义微服务模型
service_model = api.model(
    "Service",
    {
        "id": fields.String(description="服务ID"),
        "name": fields.String(required=True, description="服务名称"),
        "attribute": fields.String(description="服务属性"),
        "type": fields.String(description="服务类型"),
        "domain": fields.String(description="领域"),
        "industry": fields.String(description="行业"),
        "scenario": fields.String(description="场景"),
        "technology": fields.String(description="技术"),
        "network": fields.String(description="网络类型"),
        "port": fields.String(description="端口映射"),
        "volume": fields.String(description="数据卷映射"),
        "status": fields.String(description="服务状态"),
        "number": fields.Integer(description="服务调用次数"),
        "deleted": fields.Integer(description="是否删除"),
        "createTime": fields.Integer(description="创建时间"),
        "creatorId": fields.String(description="创建者ID"),
        "norm": fields.List(fields.Nested(norm_model), description="规范评分"),
        "source": fields.Nested(source_model, description="来源信息"),
        # REST服务字段
        "apiList": fields.List(fields.Nested(api_model), description="API列表(REST服务使用)"),
        # MCP服务专用字段
        "url": fields.String(description="MCP服务地址(MCP服务使用)"),
        "method": fields.String(description="MCP通信方法(MCP服务使用)"),
        "des": fields.String(description="MCP服务描述(MCP服务使用)"),
        "isFake": fields.Integer(description="是否使用假数据(MCP服务使用)"),
        "tools": fields.List(fields.Nested(tool_model), description="MCP工具列表(MCP服务使用)"),
        "exampleMsg": fields.Raw(description="示例消息(MCP服务使用)"),
        "upgradeAdvice": fields.Raw(description="升级建议（我的成果）"),
        "updateStrategy": fields.Raw(description="更新策略（我的成果）"),
        "algorithmArtifact": fields.Raw(description="算法运行状态与输入规范"),
        "onlineUsage": fields.Raw(description="在线使用能力"),
        # 销售相关字段
        "isForSale": fields.Boolean(description="是否对外销售"),
        "salePrice": fields.Float(description="销售价格"),
        "saleDescription": fields.String(description="销售说明"),
        "saleStatus": fields.String(description="销售状态"),
    }
)

upgrade_advice_model = api.model(
    "UpgradeAdvice",
    {
        "leadingAnalysis": fields.String(description="领先情况分析"),
        "autoUpgradeSuggestion": fields.String(description="自动升级建议"),
        "manualUpdateSuggestion": fields.String(description="人工更新建议"),
        "generatedAt": fields.Integer(description="生成时间"),
        "generatorUserId": fields.String(description="生成用户ID"),
    },
)

upgrade_advice_save_model = api.model(
    "UpgradeAdviceSave",
    {
        "leadingAnalysis": fields.String(description="领先情况分析"),
        "autoUpgradeSuggestion": fields.String(description="自动升级建议"),
        "manualUpdateSuggestion": fields.String(description="人工更新建议"),
    },
)

# 定义创建微服务请求模型
service_create_model = api.model(
    "ServiceCreate",
    {
        "name": fields.String(required=True, description="服务名称"),
        "attribute": fields.String(description="服务属性"),
        "type": fields.String(description="服务类型"),
        "domain": fields.String(description="领域"),
        "industry": fields.String(description="行业"),
        "scenario": fields.String(description="场景"),
        "technology": fields.String(description="技术"),
        "network": fields.String(description="网络类型"),
        "port": fields.String(description="端口映射"),
        "volume": fields.String(description="数据卷映射"),
        "status": fields.String(description="服务状态"),
        "number": fields.Integer(description="服务调用次数", default=0),
        "norm": fields.List(fields.Nested(norm_model), description="规范评分"),
        "source": fields.Nested(source_model, description="来源信息"),
        "apiList": fields.List(fields.Nested(api_model), description="API列表")
    }
)

# 定义微服务响应模型
service_response = api.model(
    "ServiceResponse",
    {
        "status": fields.String(description="响应状态"),
        "message": fields.String(description="响应消息"),
        "service": fields.Nested(service_model, description="微服务信息")
    }
)

# 定义微服务列表响应模型
services_response = api.model(
    "ServicesResponse",
    {
        "status": fields.String(description="响应状态"),
        "message": fields.String(description="响应消息"),
        "total": fields.Integer(description="总记录数"),
        "services": fields.List(fields.Nested(service_model), description="微服务列表")
    }
)

service_list_api_brief = api.model(
    "ServiceListApiBrief",
    {
        "responseFileName": fields.String(description="响应文件名(想定式生成算法)"),
    },
)

service_list_item_model = api.model(
    "ServiceListItem",
    {
        "id": fields.String(description="服务ID"),
        "name": fields.String(description="服务名称"),
        "attribute": fields.String(description="服务属性"),
        "type": fields.String(description="服务类型"),
        "domain": fields.String(description="领域"),
        "industry": fields.String(description="行业"),
        "scenario": fields.String(description="场景"),
        "technology": fields.String(description="技术"),
        "network": fields.String(description="网络类型"),
        "port": fields.String(description="端口映射"),
        "volume": fields.String(description="数据卷映射"),
        "status": fields.String(description="服务状态"),
        "number": fields.Integer(description="服务调用次数"),
        "deleted": fields.Integer(description="是否删除"),
        "createTime": fields.Integer(description="创建时间"),
        "creatorId": fields.String(description="创建者ID"),
        "norm": fields.List(fields.Nested(norm_model), description="规范评分"),
        "source": fields.Nested(source_model, description="来源信息"),
        "apiList": fields.List(fields.Nested(service_list_api_brief), description="仅想定式生成算法含文件名"),
        "isForSale": fields.Boolean(description="是否可售"),
        "salePrice": fields.Float(description="销售价格"),
        "saleDescription": fields.String(description="销售说明"),
        "saleStatus": fields.String(description="销售状态"),
        "onlineUsage": fields.Raw(description="在线使用能力"),
    },
)

services_list_response = api.model(
    "ServicesListResponse",
    {
        "status": fields.String(description="响应状态"),
        "message": fields.String(description="响应消息"),
        "total": fields.Integer(description="总记录数"),
        "page": fields.Integer(description="当前页码，未分页时为 null"),
        "pageSize": fields.Integer(description="每页条数，未分页时为 null"),
        "services": fields.List(fields.Nested(service_list_item_model), description="微服务列表(精简)"),
    },
)

mcp_tool_option_model = api.model(
    "McpToolOption",
    {
        "id": fields.String(description="工具ID"),
        "name": fields.String(description="工具名称"),
        "description": fields.String(description="工具描述"),
        "des": fields.String(description="工具描述(兼容字段)"),
    },
)

mcp_service_option_model = api.model(
    "McpServiceOption",
    {
        "id": fields.String(description="服务ID"),
        "name": fields.String(description="服务名称"),
        "status": fields.String(description="服务状态"),
        "des": fields.String(description="服务描述"),
        "url": fields.String(description="MCP 地址"),
        "method": fields.String(description="通信方法"),
        "isFake": fields.Boolean(description="是否为模拟数据"),
        "tools": fields.List(fields.Nested(mcp_tool_option_model), description="工具列表"),
    },
)

mcp_options_response = api.model(
    "McpOptionsResponse",
    {
        "status": fields.String(description="响应状态"),
        "message": fields.String(description="响应消息"),
        "total": fields.Integer(description="总记录数"),
        "services": fields.List(fields.Nested(mcp_service_option_model), description="MCP 服务选项"),
    },
)

# 定义简单响应模型
simple_response = api.model(
    "SimpleResponse",
    {
        "status": fields.String(description="响应状态"),
        "message": fields.String(description="响应消息"),
    },
)

# 定义错误响应模型
error_response = api.model(
    "ErrorResponse",
    {
        "status": fields.String(description="响应状态", default="error"),
        "message": fields.String(description="错误信息")
    }
)

# 定义批量获取请求模型
batch_request_model = api.model(
    "BatchRequest",
    {
        "ids": fields.List(fields.String, required=True, description="服务ID列表", min_items=1, max_items=100)
    }
)

# 定义批量获取响应模型
batch_response_model = api.model(
    "BatchResponse",
    {
        "status": fields.String(description="响应状态"),
        "message": fields.String(description="响应消息"),
        "total": fields.Integer(description="成功获取的记录数"),
        "services": fields.List(fields.Nested(service_model), description="成功获取的微服务列表"),
        "notFound": fields.List(fields.String, description="不存在的服务ID列表")
    }
)


def _require_login_user():
    user = get_request_user()
    if not user:
        return None, ({"status": "error", "message": "请先登录"}, 401)
    return user, None


def _visible_services(services):
    """草稿只对创建者可见。"""
    user = get_request_user()
    return [item for item in services if item.get("status") != "draft" or (
        user and str(item.get("creatorId") or "") == str(user.id)
    )]


def _can_manage_service(user, service):
    return str(service.get("creatorId") or "") == str(user.id) or audit_service.has_admin_permission(user)


def _algorithm_access(service_id, user):
    service = Service.query.filter_by(id=service_id, type="generated_algorithm", deleted=0).first()
    if not service or (service.status == "draft" and str(service.creator_id) != str(user.id)):
        return None
    if service.is_for_sale and str(service.creator_id) != str(user.id):
        purchased = UserServiceRelation.query.filter_by(
            service_id=service_id, user_id=user.id, relation_type="purchased"
        ).first()
        if not purchased:
            return None
    if service.domain == "health" and str(service.creator_id) != str(user.id) and not audit_service.has_admin_permission(user):
        if not _clinical_approved(service):
            return None
        artifact = AlgorithmArtifact.query.filter_by(service_id=service_id).first()
        source = json.loads(artifact.source_json or "{}") if artifact else {}
        if not source.get("publicTrialEnabled"):
            return None
    return service


_CLINICAL_PREFIX = "ZZF_CLINICAL_V1:"


def _clinical_card(service):
    raw = service.source.company_introduce if service.source else ""
    if service.domain != "health" or not raw.startswith(_CLINICAL_PREFIX):
        return None
    try:
        card = json.loads(raw[len(_CLINICAL_PREFIX):])
    except (ValueError, TypeError):
        return None
    return card if isinstance(card, dict) else None


def _clinical_approved(service):
    card = _clinical_card(service)
    return bool(card and card.get("reviewStatus") == "approved" and all(card.get(key) for key in ("population", "inputs", "output", "intendedUse")))


def _pending_clinical_source(source):
    if not isinstance(source, dict):
        return source
    raw = source.get("companyIntroduce", "")
    if not isinstance(raw, str) or not raw.startswith(_CLINICAL_PREFIX):
        return source
    try:
        card = json.loads(raw[len(_CLINICAL_PREFIX):])
        if isinstance(card, dict):
            card["reviewStatus"] = "pending"
            return {**source, "companyIntroduce": _CLINICAL_PREFIX + json.dumps(card, ensure_ascii=False)}
    except (ValueError, TypeError):
        pass
    return source


def _attach_online_usage(services, user):
    ids = [item["id"] for item in services if item.get("type") == "generated_algorithm"]
    artifacts = {item.service_id: item for item in AlgorithmArtifact.query.filter(AlgorithmArtifact.service_id.in_(ids)).all()} if ids else {}
    purchased_ids = set()
    if user and ids:
        purchased_ids = {row.service_id for row in UserServiceRelation.query.filter(
            UserServiceRelation.user_id == user.id,
            UserServiceRelation.relation_type == "purchased",
            UserServiceRelation.service_id.in_(ids),
        ).all()}
    for item in services:
        if item.get("type") != "generated_algorithm":
            continue
        artifact = artifacts.get(item["id"])
        can_access = bool(user) and (not item.get("isForSale") or
            str(item.get("creatorId")) == str(user.id) or item["id"] in purchased_ids)
        clinical_public = item.get("domain") != "health" or _clinical_approved(
            Service.query.filter_by(id=item["id"]).first()
        )
        owner = bool(user) and str(item.get("creatorId")) == str(user.id)
        enabled = bool(json.loads(artifact.source_json or "{}").get("publicTrialEnabled")) if artifact else False
        can_run = bool(can_access and artifact and artifact.status == "ready" and (owner or (clinical_public and enabled)))
        reason = None
        if not can_run:
            if not user:
                reason = "请先登录"
            elif not can_access:
                reason = "请先购买该模型"
            elif not artifact:
                reason = "尚未配置在线运行规范"
            elif artifact.status != "ready":
                reason = artifact.validation_error or "模型尚未通过样例验证"
            elif not clinical_public:
                reason = "模型尚未通过目录审核"
            else:
                reason = "作者尚未开启公开试用"
        item["onlineUsage"] = {
            "supported": bool(artifact),
            "canRun": can_run,
            "status": artifact.status if artifact else "needs_configuration",
            "reason": reason,
            "version": artifact.version if artifact else None,
            "publicTrialEnabled": enabled,
        }
    return services


@api.route("/mine")
class MyServiceList(Resource):
    @api.doc("list_my_services")
    @api.marshal_with(services_response, code=200)
    @api.response(401, "Unauthorized", error_response)
    @api.response(500, "Server error", error_response)
    def get(self):
        """当前用户查看自己创建的成果列表"""
        user, err = _require_login_user()
        if err:
            return err
        try:
            services = service_service.get_my_services(user.id)
            return {
                "status": "success",
                "message": "获取我的成果成功",
                "total": len(services),
                "services": services,
            }, 200
        except ServiceServiceError as e:
            return {"status": "error", "message": str(e)}, 500


@api.route("")
class ServiceList(Resource):
    @api.doc("list_services")
    @api.marshal_with(services_response, code=200)
    def get(self):
        """获取所有微服务"""
        try:
            services = _visible_services(service_service.get_all_services())
            return {
                "status": "success",
                "message": "获取微服务列表成功",
                "total": len(services),
                "services": services
            }, 200
        except ServiceServiceError as e:
            return {"status": "error", "message": str(e)}, 500

    @api.doc("create_service")
    @api.expect(service_create_model)
    @api.marshal_with(service_response, code=201)
    @api.response(400, "Invalid input", error_response)
    @api.response(401, "Unauthorized", error_response)
    @api.response(500, "Server error", error_response)
    def post(self):
        """创建新微服务（需登录）"""
        user, err = _require_login_user()
        if err:
            return err

        data = request.get_json()

        if not data:
            return {"status": "error", "message": "缺少请求数据"}, 400

        if not data.get("name"):
            return {"status": "error", "message": "服务名称不能为空"}, 400

        if data.get("type") == "meta":
            return {"status": "error", "message": "元应用请使用预发布接口"}, 400

        data["creator_id"] = user.id
        if data.get("domain") == "health" and "source" in data:
            data["source"] = _pending_clinical_source(data["source"])

        try:
            service = service_service.create_service(data)
            return {
                "status": "success", 
                "message": "微服务创建成功", 
                "service": service
            }, 201
        except ServiceServiceError as e:
            return {"status": "error", "message": str(e)}, 400


@api.route("/prepublish")
class ServicePublish(Resource):
    @api.doc("prepublish_service")
    @api.expect(service_create_model)
    @api.marshal_with(service_response, code=201)
    @api.response(400, "Invalid input", error_response)
    @api.response(401, "Unauthorized", error_response)
    @api.response(500, "Server error", error_response)
    def post(self):
        """预发布新服务（需登录）"""
        user, err = _require_login_user()
        if err:
            return err

        data = request.get_json()

        if not data:
            return {"status": "error", "message": "缺少请求数据"}, 400

        if not data.get("name"):
            return {"status": "error", "message": "服务名称不能为空"}, 400

        if data.get("type") != "meta":
            return {"status": "error", "message": "预发布接口仅接受元应用"}, 400

        try:
            service_service.validate_meta_app_prepublish(data)
        except ServiceServiceError as e:
            return {"status": "error", "message": str(e)}, 400

        data["status"] = "pre_release_unrated"
        data["creator_id"] = user.id

        try:
            service = service_service.create_service(data)
        except ServiceServiceError as e:
            return {"status": "error", "message": str(e)}, 400

        return {
            "status": "success",
            "message": "元应用预发布成功",
            "service": service
        }, 201


@api.route("/<string:id>")
@api.param("id", "微服务ID")
@api.response(404, "Service not found", error_response)
class ServiceResource(Resource):
    @api.doc("get_service")
    @api.marshal_with(service_response, code=200)
    def get(self, id):
        """获取指定ID的微服务"""
        try:
            service = service_service.get_service_by_id(id)
            if service.get("status") == "draft":
                user = get_request_user()
                if not user or str(service.get("creatorId") or "") != str(user.id):
                    return {"status": "error", "message": "微服务不存在"}, 404
            return {
                "status": "success", 
                "message": "获取微服务成功", 
                "service": service
            }, 200
        except ServiceServiceError as e:
            return {"status": "error", "message": str(e)}, 404

    @api.doc("update_service")
    @api.expect(service_create_model)
    @api.marshal_with(service_response, code=200)
    @api.response(400, "Invalid input", error_response)
    @api.response(404, "Service not found", error_response)
    @api.response(500, "Server error", error_response)
    def post(self, id):
        """更新指定ID的微服务"""
        user, err = _require_login_user()
        if err:
            return err
        try:
            existing = service_service.get_service_by_id(id)
        except ServiceServiceError as e:
            return {"status": "error", "message": str(e)}, 404
        if not _can_manage_service(user, existing):
            return {"status": "error", "message": "无权修改此成果"}, 403
        data = request.get_json()

        if not data:
            return {"status": "error", "message": "缺少请求数据"}, 400
        if "creator_id" in data or "creatorId" in data or "type" in data:
            return {"status": "error", "message": "不允许修改成果归属或类型"}, 400
        if "status" in data and data["status"] != existing.get("status") and not audit_service.has_admin_permission(user):
            return {"status": "error", "message": "请通过专用接口变更成果状态"}, 400
        if (existing.get("domain") == "health" or data.get("domain") == "health") and "source" in data:
            data["source"] = _pending_clinical_source(data["source"])

        try:
            service = service_service.update_service(id, data)
            return {
                "status": "success", 
                "message": "微服务更新成功", 
                "service": service
            }, 200
        except ServiceServiceError as e:
            if "不存在" in str(e):
                return {"status": "error", "message": str(e)}, 404
            return {"status": "error", "message": str(e)}, 400


@api.route("/<string:id>/upgrade-advice")
@api.param("id", "微服务ID")
class ServiceUpgradeAdviceResource(Resource):
    @api.doc("save_service_upgrade_advice")
    @api.expect(upgrade_advice_save_model)
    @api.marshal_with(service_response, code=200)
    @api.response(401, "Unauthorized", error_response)
    @api.response(403, "Forbidden", error_response)
    @api.response(404, "Service not found", error_response)
    def post(self, id):
        """保存当前用户成果的升级建议"""
        user, err = _require_login_user()
        if err:
            return err

        data = request.get_json(silent=True) or {}
        try:
            advice = service_service.save_upgrade_advice(id, user.id, data)
            service = service_service.get_service_by_id(id)
            service["upgradeAdvice"] = advice
            return {
                "status": "success",
                "message": "升级建议保存成功",
                "service": service,
            }, 200
        except ServiceServiceError as e:
            message = str(e)
            if "无权" in message:
                return {"status": "error", "message": message}, 403
            if "不存在" in message:
                return {"status": "error", "message": message}, 404
            return {"status": "error", "message": message}, 400


@api.route("/<string:id>/scenario-generated-code")
@api.param("id", "微服务ID")
class ServiceScenarioGeneratedCode(Resource):
    @api.doc("download_scenario_generated_code")
    @api.response(404, "Not found", error_response)
    def get(self, id):
        """下载想定式开发生成的算法源码（仅 type=generated_algorithm）"""
        user, err = _require_login_user()
        if err:
            return err
        try:
            service = service_service.get_service_by_id(id)
            if str(service.get("creatorId") or "") != str(user.id):
                return {"status": "error", "message": "无权下载此成果源码"}, 403
            path, download_name = service_service.get_scenario_generated_code_path(id)
            return send_file(
                path,
                as_attachment=True,
                download_name=download_name,
                mimetype="text/x-python",
            )
        except ServiceServiceError as e:
            return {"status": "error", "message": str(e)}, 404


@api.route("/search")
class ServiceSearch(Resource):
    @api.doc("search_services")
    @api.param("keyword", "搜索关键词")
    @api.marshal_with(services_response, code=200)
    def get(self):
        """搜索微服务"""
        keyword = request.args.get("keyword", "")
        try:
            services = _visible_services(service_service.search_services(keyword))
            return {
                "status": "success",
                "message": "搜索微服务成功",
                "total": len(services),
                "services": services
            }, 200
        except ServiceServiceError as e:
            return {"status": "error", "message": str(e)}, 500


@api.route("/smart-search")
class ServiceSmartSearch(Resource):
    @api.doc(
        "smart_search_services",
        description="""
        领域内智能检索：将名称/通用描述/作用/功能/技术要求拆词后，
        对服务名称、API 描述、来源介绍、行业场景技术编码等现有文本做全表模糊匹配。

        说明：除 name 外，其余 4 个表单字段在 services 表无独立列，仅作为检索词参与匹配。
        """,
    )
    @api.param("domain", "领域 code", required=True)
    @api.param("name", "名称")
    @api.param("description", "通用描述")
    @api.param("role", "作用")
    @api.param("function", "功能")
    @api.param("requirement", "技术要求")
    @api.marshal_with(services_list_response, code=200)
    @api.response(400, "Invalid input", error_response)
    def get(self):
        """智能检索微服务（领域内全表模糊匹配）"""
        domain = (request.args.get("domain") or "").strip()
        if not domain:
            return {"status": "error", "message": "缺少 domain 参数"}, 400

        fields = {
            "name": request.args.get("name") or "",
            "description": request.args.get("description") or "",
            "role": request.args.get("role") or "",
            "function": request.args.get("function") or "",
            "requirement": request.args.get("requirement") or "",
        }
        if not any(str(value).strip() for value in fields.values()):
            return {"status": "error", "message": "请至少填写一个检索条件"}, 400

        try:
            services = _visible_services(service_service.smart_search(domain, **fields))
            return {
                "status": "success",
                "message": "智能检索成功",
                "total": len(services),
                "page": None,
                "pageSize": None,
                "services": services,
            }, 200
        except ServiceServiceError as e:
            return {"status": "error", "message": str(e)}, 400


@api.route("/filter")
class ServiceFilter(Resource):
    @api.doc("filter_services", description="""
        筛选微服务接口，可以组合多个条件进行筛选。
        
        所有参数都支持多个值，多个值用逗号(,)分隔。
        
        可用筛选参数及其含义：
        - attribute: 服务属性 (non_intelligent-非智能体服务, open_source-开源模型, paid-付费模型, custom-定制模型)
        - type: 服务类型 (atomic-原子微服务-REST, atomic_mcp-原子微服务-MCP, meta-元应用服务, generated_algorithm-想定式生成算法)
        - domain: 领域 (aml-跨境支付AI监测, aircraft-无人飞机AI监控, health-乡村医疗AI服务, agriculture-数字农业AI服务, 
                      evtol-低空飞行AI应用, ecommerce-跨境电商AI应用, homeAI-家庭陪伴AI应用)
        - industry: 行业 (取决于domain，查看对应domain的industry字典)
        - scenario: 场景 (取决于domain，查看对应domain的scenario字典)
        - technology: 技术 (取决于domain，查看对应domain的technology字典)
        - status: 服务状态 (not_deployed-未部署, deploying-部署中, pre_release_unrated-预发布(未测评), pre_release_pending-预发布(待平台测评), released-已发布, error-服务异常)
        
        示例请求：
        GET /api/services/filter?attribute=open_source&domain=aml&status=released
        GET /api/services/filter?attribute=open_source,paid&domain=aml,health&type=atomic,meta
        GET /api/services/filter?status=released,error&domain=aml
    """)
    @api.param("attribute", "服务属性 (non_intelligent-非智能体服务, open_source-开源模型, paid-付费模型, custom-定制模型)，多个值用逗号分隔")
    @api.param("type", "服务类型 (atomic, atomic_mcp, meta, generated_algorithm)，多个值用逗号分隔")
    @api.param("domain", "领域 (aml-跨境支付AI监测, aircraft-无人飞机AI监控, health-乡村医疗AI服务, agriculture-数字农业AI服务, evtol-低空飞行AI应用, ecommerce-跨境电商AI应用, homeAI-家庭陪伴AI应用)，多个值用逗号分隔")
    @api.param("industry", "行业 (取决于domain，查看对应domain的industry字典)，多个值用逗号分隔")
    @api.param("scenario", "场景 (取决于domain，查看对应domain的scenario字典)，多个值用逗号分隔")
    @api.param("technology", "技术 (取决于domain，查看对应domain的technology字典)，多个值用逗号分隔")
    @api.param("status", "服务状态 (not_deployed-未部署, deploying-部署中, pre_release_unrated-预发布(未测评), pre_release_pending-预发布(待平台测评), released-已发布, error-服务异常)，多个值用逗号分隔")
    @api.param("page", "页码，从 1 开始；与 pageSize 同时传入时启用分页")
    @api.param("pageSize", "每页条数，最大 100；与 page 同时传入时启用分页")
    @api.marshal_with(services_list_response, code=200)
    def get(self):
        """筛选微服务（列表精简视图，可选分页）"""
        filters = {}
        valid_filters = ["attribute", "type", "domain", "industry", "scenario", "technology", "status"]
        
        for key in valid_filters:
            value = request.args.get(key)
            # 只处理非空且有实际内容的参数值
            if value is not None and value.strip():
                # 所有参数都支持多个值，用逗号分隔
                # 过滤掉空字符串和只包含空白字符的值
                value_list = [v.strip() for v in value.split(",") if v.strip()]
                if value_list:
                    filters[key] = value_list

        page_raw = request.args.get("page")
        page_size_raw = request.args.get("pageSize")
        page = None
        page_size = None
        if page_raw is not None and page_size_raw is not None:
            try:
                page = int(page_raw)
                page_size = int(page_size_raw)
            except (TypeError, ValueError):
                return {"status": "error", "message": "page 与 pageSize 必须为整数"}, 400
        
        try:
            user = get_request_user()
            result = service_service.filter_services(
                page=page, page_size=page_size,
                visible_user_id=user.id if user else None, **filters
            )
            return {
                "status": "success",
                "message": "筛选微服务成功",
                "total": result["total"],
                "page": result.get("page"),
                "pageSize": result.get("pageSize"),
                "services": _attach_online_usage(result["services"], user),
            }, 200
        except ServiceServiceError as e:
            return {"status": "error", "message": str(e)}, 500


@api.route("/mcp-options")
class ServiceMcpOptions(Resource):
    @api.doc("mcp_service_options", description="仿真构建 MCP 服务选择器：返回含 tools 的选项列表，不分页。")
    @api.param("domain", "领域 code", required=True)
    @api.marshal_with(mcp_options_response, code=200)
    @api.response(400, "Invalid input", error_response)
    def get(self):
        """获取 MCP 服务选项（含 tools）"""
        domain = request.args.get("domain")
        if not domain or not domain.strip():
            return {"status": "error", "message": "缺少 domain 参数"}, 400
        try:
            options = service_service.get_mcp_options(domain.strip())
            return {
                "status": "success",
                "message": "获取 MCP 服务选项成功",
                "total": len(options),
                "services": options,
            }, 200
        except ServiceServiceError as e:
            return {"status": "error", "message": str(e)}, 400


scenario_generated_upload_parser = api.parser()
scenario_generated_upload_parser.add_argument(
    "file", location="files", type=FileStorage, required=True, help=".py 源码文件"
)
scenario_generated_upload_parser.add_argument(
    "test_file", location="files", type=FileStorage, required=False,
    help="配套测试文件 .py（可选，用于平台留存与后续复检）"
)
scenario_generated_upload_parser.add_argument(
    "dataset_file", location="files", type=FileStorage, required=False,
    help="生成时使用的数据集文件（可选，用于留存与后续真实数据复检）"
)
scenario_generated_upload_parser.add_argument(
    "name", location="form", type=str, required=True, help="服务/算法展示名称"
)
scenario_generated_upload_parser.add_argument(
    "domain", location="form", type=str, required=True, help="垂直领域 code"
)
scenario_generated_upload_parser.add_argument(
    "industry", location="form", type=str, required=False, help="行业 code"
)
scenario_generated_upload_parser.add_argument(
    "scenario", location="form", type=str, required=False, help="场景 code"
)
scenario_generated_upload_parser.add_argument(
    "technology", location="form", type=str, required=False, help="技术 code"
)
scenario_generated_upload_parser.add_argument(
    "attribute", location="form", type=str, required=False, help="服务属性，默认 custom"
)
scenario_generated_upload_parser.add_argument(
    "source", location="form", type=str, required=False, help="来源信息 JSON 字符串"
)
scenario_generated_upload_parser.add_argument(
    "algorithm_spec", location="form", type=str, required=False, help="算法输入输出规范 JSON"
)
scenario_generated_upload_parser.add_argument(
    "reference_files", location="files", type=FileStorage, action="append", required=False,
    help="Reference PDF or DOCX files used to reproduce the algorithm",
)
scenario_generated_upload_parser.add_argument(
    "smoke_input", location="form", type=str, required=False, help="算法测试输入 JSON"
)
scenario_generated_upload_parser.add_argument(
    "draft_id", location="form", type=str, required=False, help="待完成的本人算法草稿 ID"
)


@api.route("/scenario-generated/upload")
class ScenarioGeneratedUpload(Resource):
    @api.doc("upload_scenario_generated_algorithm")
    @api.expect(scenario_generated_upload_parser)
    @api.marshal_with(service_response, code=201)
    @api.response(400, "Invalid input", error_response)
    @api.response(401, "Unauthorized", error_response)
    @api.response(500, "Server error", error_response)
    def post(self):
        """想定式开发：上传生成的 Python 源码并登记为可检索资源（需登录）"""
        user, err = _require_login_user()
        if err:
            return err

        args = scenario_generated_upload_parser.parse_args()
        py_file = args["file"]
        if not py_file or not py_file.filename:
            return {"status": "error", "message": "缺少源码文件"}, 400

        meta = {
            "name": args.get("name"),
            "domain": args.get("domain"),
            "industry": args.get("industry"),
            "scenario": args.get("scenario"),
            "technology": args.get("technology"),
            "attribute": args.get("attribute"),
        }
        if args.get("source"):
            try:
                meta["source"] = _pending_clinical_source(json.loads(args["source"]))
                # Only a validated catalog publication can create a preset artifact.
                if isinstance(meta["source"], dict):
                    meta["source"].pop("presetDemo", None)
            except json.JSONDecodeError as e:
                return {"status": "error", "message": f"source JSON 格式错误: {str(e)}"}, 400

        meta["creator_id"] = user.id
        meta["test_file"] = args.get("test_file")
        meta["dataset_file"] = args.get("dataset_file")
        meta["reference_files"] = args.get("reference_files") or []
        if args.get("draft_id"):
            meta["draft_id"] = args["draft_id"]
        if args.get("algorithm_spec") or args.get("smoke_input"):
            try:
                meta["algorithm_spec"] = json.loads(args.get("algorithm_spec") or "{}")
                meta["smoke_input"] = json.loads(args.get("smoke_input") or "{}")
            except json.JSONDecodeError:
                return {"status": "error", "message": "算法规范或测试输入不是有效 JSON"}, 400

        try:
            service = service_service.upload_scenario_generated_algorithm(py_file, meta)
            return {
                "status": "success",
                "message": "想定式生成算法已登记到资源库",
                "service": service,
            }, 201
        except ServiceServiceError as e:
            return {"status": "error", "message": str(e)}, 400


@api.route("/<string:id>/clinical-artifact")
@api.route("/<string:id>/algorithm-artifact")
class ClinicalAlgorithmArtifactResource(Resource):
    def get(self, id):
        user, err = _require_login_user()
        if err:
            return err
        service = _algorithm_access(id, user)
        if not service:
            return {"status": "error", "message": "算法模型不存在或无权查看"}, 404
        try:
            artifact = get_artifact(id).to_dict()
            if str(service.creator_id) != str(user.id) and not audit_service.has_admin_permission(user):
                artifact.pop("source", None)
                artifact.pop("codeSha256", None)
                artifact.pop("validationError", None)
            return {"status": "success", "artifact": artifact}, 200
        except ClinicalAlgorithmError as exc:
            return {"status": "error", "message": str(exc)}, 404


@api.route("/<string:id>/clinical-artifact/configure")
class ClinicalAlgorithmConfigureResource(Resource):
    def post(self, id):
        user, err = _require_login_user()
        if err:
            return err
        service = Service.query.filter_by(id=id, type="generated_algorithm", domain="health", deleted=0).first()
        if not service or (str(service.creator_id) != str(user.id) and not audit_service.has_admin_permission(user)):
            return {"status": "error", "message": "模型不存在或无权配置"}, 404
        payload = request.get_json(silent=True) or {}
        try:
            code_path, _ = service_service.get_scenario_generated_code_path(id)
            artifact = configure_artifact(id, code_path, payload.get("spec"), payload.get("smokeInput"), payload.get("expectedVersion"))
            card = _clinical_card(service)
            if card and card.get("reviewStatus") == "approved":
                card["reviewStatus"] = "pending"
                service.source.company_introduce = _CLINICAL_PREFIX + json.dumps(card, ensure_ascii=False)
                from app.extensions import db
                db.session.commit()
            return {"status": "success", "artifact": artifact.to_dict()}, 200
        except (ClinicalAlgorithmError, ServiceServiceError, OSError, SyntaxError, UnicodeError) as exc:
            return {"status": "error", "message": str(exc)}, 400


@api.route("/<string:id>/clinical-artifact/parameters")
class ClinicalAlgorithmParametersResource(Resource):
    def get(self, id):
        user, err = _require_login_user()
        if err:
            return err
        service = Service.query.filter_by(id=id, type="generated_algorithm", domain="health", deleted=0).first()
        if not service or (str(service.creator_id) != str(user.id) and not audit_service.has_admin_permission(user)):
            return {"status": "error", "message": "模型不存在或无权配置"}, 404
        try:
            code_path, _ = service_service.get_scenario_generated_code_path(id)
            source_code = Path(code_path).read_text(encoding="utf-8")
            return {"status": "success", "parameters": describe_parameters(source_code)}, 200
        except (ClinicalAlgorithmError, ServiceServiceError, OSError, SyntaxError, UnicodeError) as exc:
            return {"status": "error", "message": str(exc)}, 400


@api.route("/<string:id>/clinical-run")
@api.route("/<string:id>/algorithm-run")
class ClinicalAlgorithmRunResource(Resource):
    def post(self, id):
        user, err = _require_login_user()
        if err:
            return err
        if not _algorithm_access(id, user):
            return {"status": "error", "message": "算法模型不存在或无权运行"}, 404
        try:
            artifact = get_artifact(id)
            if artifact.status != "ready":
                return {"status": "error", "message": "该模型尚未通过运行验证"}, 409
            payload = request.get_json(silent=True) or {}
            spec = json.loads(artifact.spec_json)
            if payload.get("version") != artifact.version:
                return {"status": "error", "message": "模型版本已更新，请刷新运行规范"}, 409
            values = validate_input(spec, payload.get("inputs"))
            validate_units(spec, payload.get("units") or {})
            code_path, _ = service_service.get_scenario_generated_code_path(id)
            verify_artifact_code(artifact, code_path)
            from app.extensions import db
            started_at = int(time.time() * 1000)
            AlgorithmRun.query.filter_by(user_id=str(user.id), status="running").filter(
                AlgorithmRun.started_at < started_at - 60000
            ).update({"status": "interrupted", "error_code": "RUN_INTERRUPTED",
                      "finished_at": started_at}, synchronize_session=False)
            db.session.commit()
            recent = AlgorithmRun.query.filter_by(user_id=str(user.id)).filter(
                AlgorithmRun.started_at >= started_at - 60000
            ).count()
            active = AlgorithmRun.query.filter_by(user_id=str(user.id), status="running").count()
            if recent >= 30 or active >= 1:
                return {"status": "error", "code": "RATE_LIMITED", "message": "试用请求过于频繁，请稍后重试"}, 429
            run = AlgorithmRun(id=str(uuid4()), service_id=id, user_id=str(user.id),
                               artifact_version=artifact.version, status="running", started_at=started_at)
            db.session.add(run)
            db.session.commit()
            try:
                result = validate_output(spec, run_isolated(code_path, values, artifact.code_sha256))
            except ClinicalAlgorithmError as exc:
                run.status = "failed"
                run.error_code = "RUN_TIMEOUT" if "超时" in str(exc) else "RUN_FAILED"
                run.finished_at = int(time.time() * 1000)
                run.duration_ms = run.finished_at - started_at
                db.session.commit()
                return {"status": "error", "code": run.error_code, "message": str(exc), "runId": run.id}, 400
            run.status = "succeeded"
            run.finished_at = int(time.time() * 1000)
            run.duration_ms = run.finished_at - started_at
            db.session.commit()
            return {"status": "success", "runId": run.id, "durationMs": run.duration_ms,
                    "result": result, "version": artifact.version}, 200
        except (ClinicalAlgorithmError, ServiceServiceError) as exc:
            return {"status": "error", "message": str(exc)}, 400


@api.route("/<string:id>/algorithm-runs")
class ClinicalAlgorithmRunsResource(Resource):
    def get(self, id):
        user, err = _require_login_user()
        if err:
            return err
        service = _algorithm_access(id, user)
        if not service:
            return {"status": "error", "message": "模型不存在或无权查看"}, 404
        from app.extensions import db
        expired_at = int(time.time() * 1000) - 60000
        AlgorithmRun.query.filter_by(service_id=id, status="running").filter(
            AlgorithmRun.started_at < expired_at
        ).update({"status": "interrupted", "error_code": "RUN_INTERRUPTED",
                  "finished_at": int(time.time() * 1000)}, synchronize_session=False)
        db.session.commit()
        query = AlgorithmRun.query.filter_by(service_id=id)
        if str(service.creator_id) != str(user.id) and not audit_service.has_admin_permission(user):
            query = query.filter_by(user_id=str(user.id))
        runs = query.order_by(AlgorithmRun.started_at.desc()).limit(30).all()
        return {"status": "success", "runs": [run.to_dict() for run in runs]}, 200


@api.route("/clinical-catalog")
class ClinicalCatalog(Resource):
    def get(self):
        """Clinical site catalog: approved models only, regardless of legacy domain tags."""
        query = (request.args.get("q") or "").strip().lower()
        services = Service.query.filter_by(type="generated_algorithm", domain="health", deleted=0).all()
        visible = [service.to_dict() for service in services if service.status != "draft" and _clinical_approved(service) and (
            not query or query in f"{service.name} {service.scenario} {service.source.ms_introduce if service.source else ''}".lower()
        )]
        _attach_online_usage(visible, get_request_user())
        return {"status": "success", "services": visible, "total": len(visible)}, 200


@api.route("/clinical-catalog/<string:id>")
class ClinicalCatalogItem(Resource):
    def get(self, id):
        service = Service.query.filter_by(id=id, type="generated_algorithm", domain="health", deleted=0).first()
        if not service or service.status == "draft" or not _clinical_approved(service):
            return {"status": "error", "message": "临床模型不存在或未通过目录审核"}, 404
        item = service.to_dict()
        _attach_online_usage([item], get_request_user())
        return {"status": "success", "service": item}, 200


@api.route("/<string:id>/clinical-trial-policy")
class ClinicalTrialPolicy(Resource):
    def post(self, id):
        user, err = _require_login_user()
        if err:
            return err
        service = Service.query.filter_by(id=id, type="generated_algorithm", domain="health", deleted=0).first()
        if not service or (str(service.creator_id) != str(user.id) and not audit_service.has_admin_permission(user)):
            return {"status": "error", "message": "模型不存在或无权配置"}, 404
        artifact = AlgorithmArtifact.query.filter_by(service_id=id).first()
        if not artifact:
            return {"status": "error", "message": "请先登记模型运行规范"}, 409
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload.get("enabled"), bool):
            return {"status": "error", "message": "enabled 必须为布尔值"}, 400
        if payload["enabled"] and artifact.status != "ready":
            return {"status": "error", "message": "模型样例验证通过后才能开启试用"}, 409
        source = json.loads(artifact.source_json or "{}")
        source["publicTrialEnabled"] = payload["enabled"]
        artifact.source_json = json.dumps(source, ensure_ascii=False)
        from app.extensions import db
        db.session.commit()
        return {"status": "success", "enabled": payload["enabled"]}, 200


@api.route("/<string:id>/clinical-reference-check")
class ClinicalReferenceCheck(Resource):
    def post(self, id):
        user, err = _require_login_user()
        if err:
            return err
        service = Service.query.filter_by(id=id, type="generated_algorithm", domain="health", deleted=0).first()
        if not service or (str(service.creator_id) != str(user.id) and not audit_service.has_admin_permission(user)):
            return {"status": "error", "message": "模型不存在或无权验证"}, 404
        payload = request.get_json(silent=True) or {}
        citation = str(payload.get("citation") or "").strip()
        if not citation or len(citation) > 300 or "expected" not in payload:
            return {"status": "error", "message": "请填写原文页码或公式号及预期输出"}, 400
        try:
            if len(json.dumps(payload["expected"], ensure_ascii=False, allow_nan=False)) > 16384:
                return {"status": "error", "message": "对照输出不能超过 16 KB"}, 400
        except (TypeError, ValueError):
            return {"status": "error", "message": "对照输出必须是有限的 JSON 数据"}, 400
        abs_tol, rel_tol = payload.get("absoluteTolerance", 1e-6), payload.get("relativeTolerance", 1e-6)
        if any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0 or value > 1 for value in (abs_tol, rel_tol)):
            return {"status": "error", "message": "误差容忍度必须是 0 到 1 的有限数值"}, 400
        try:
            artifact = get_artifact(id)
            if artifact.status != "ready":
                return {"status": "error", "message": "请先通过样例运行验证"}, 409
            spec = json.loads(artifact.spec_json)
            inputs = validate_input(spec, payload.get("inputs"))
            validate_units(spec, payload.get("units") or {})
            code_path, _ = service_service.get_scenario_generated_code_path(id)
            verify_artifact_code(artifact, code_path)
            actual = run_isolated(code_path, inputs, artifact.code_sha256)
            passed = compare_reference_output(actual, payload["expected"], abs_tol, rel_tol)
            source = json.loads(artifact.source_json or "{}")
            report = {"passed": passed, "citation": citation, "expected": payload["expected"],
                      "actual": actual, "absoluteTolerance": abs_tol, "relativeTolerance": rel_tol,
                      "artifactVersion": artifact.version, "checkedAt": datetime.now(timezone.utc).isoformat()}
            source["referenceCheck"] = report
            artifact.source_json = json.dumps(source, ensure_ascii=False)
            from app.extensions import db
            db.session.commit()
            return {"status": "success", "referenceCheck": report}, 200
        except (ClinicalAlgorithmError, ServiceServiceError, TypeError, ValueError) as exc:
            return {"status": "error", "message": str(exc)}, 400


@api.route("/<string:id>/clinical-review")
class ClinicalDirectoryReview(Resource):
    def post(self, id):
        user, err = _require_login_user()
        if err:
            return err
        if not audit_service.has_admin_permission(user):
            return {"status": "error", "message": "需要审核权限"}, 403
        service = Service.query.filter_by(id=id, type="generated_algorithm", domain="health", deleted=0).first()
        card = _clinical_card(service) if service else None
        if not card or not all(card.get(key) for key in ("population", "inputs", "output", "intendedUse")):
            return {"status": "error", "message": "临床说明卡不完整"}, 400
        payload = request.get_json(silent=True) or {}
        decision = payload.get("decision")
        if decision not in ("approved", "rejected"):
            return {"status": "error", "message": "审核决定无效"}, 400
        artifact = AlgorithmArtifact.query.filter_by(service_id=id).first()
        provenance = json.loads(artifact.source_json or "{}") if artifact else {}
        if decision == "approved" and provenance.get("reproductionMode") and not (
            provenance.get("referenceCheck", {}).get("passed") and
            provenance["referenceCheck"].get("artifactVersion") == artifact.version
        ):
            return {"status": "error", "message": "复现模型需先通过原文对照用例"}, 409
        if decision == "approved" and provenance.get("reproductionMode"):
            if artifact.status != "ready":
                return {"status": "error", "message": "复现模型尚未通过样例运行"}, 409
            try:
                code_path, _ = service_service.get_scenario_generated_code_path(id)
                verify_artifact_code(artifact, code_path)
            except (ClinicalAlgorithmError, ServiceServiceError) as exc:
                return {"status": "error", "message": str(exc)}, 409
        card["reviewStatus"] = decision
        service.source.company_introduce = _CLINICAL_PREFIX + json.dumps(card, ensure_ascii=False)
        from app.extensions import db
        db.session.commit()
        return {"status": "success", "reviewStatus": decision}, 200


@api.route("/clinical-review-queue")
class ClinicalReviewQueue(Resource):
    def get(self):
        user, err = _require_login_user()
        if err:
            return err
        if not audit_service.has_admin_permission(user):
            return {"status": "error", "message": "需要审核权限"}, 403
        services = Service.query.filter_by(type="generated_algorithm", domain="health", deleted=0).all()
        pending = []
        for item in services:
            if item.status == "draft" or (_clinical_card(item) or {}).get("reviewStatus") != "pending":
                continue
            details = item.to_dict()
            artifact = AlgorithmArtifact.query.filter_by(service_id=item.id).first()
            provenance = json.loads(artifact.source_json or "{}") if artifact else {}
            details["referenceAssets"] = provenance.get("referenceAssets", [])
            details["referenceCheck"] = provenance.get("referenceCheck")
            details["reproductionMode"] = bool(provenance.get("reproductionMode"))
            pending.append(details)
        return {"status": "success", "services": pending, "total": len(pending)}, 200


@api.route("/<string:id>/clinical-reference/<int:index>")
class ClinicalReferenceDownload(Resource):
    def get(self, id, index):
        user, err = _require_login_user()
        if err:
            return err
        service = Service.query.filter_by(id=id, type="generated_algorithm", domain="health", deleted=0).first()
        if not service or (str(service.creator_id) != str(user.id) and not audit_service.has_admin_permission(user)):
            return {"status": "error", "message": "资料不存在或无权读取"}, 404
        artifact = AlgorithmArtifact.query.filter_by(service_id=id).first()
        assets = json.loads(artifact.source_json or "{}").get("referenceAssets", []) if artifact else []
        if not isinstance(assets, list) or index < 0 or index >= len(assets):
            return {"status": "error", "message": "参考资料不存在"}, 404
        asset = assets[index]
        stored_name = secure_filename(asset.get("storedName", "")) if isinstance(asset, dict) else ""
        path = Path(current_app.config["UPLOAD_FOLDER"]) / "generated_algorithm" / id / "references" / stored_name
        if not stored_name or not path.is_file():
            return {"status": "error", "message": "参考资料文件不存在"}, 404
        return send_file(path, as_attachment=True, download_name=asset.get("name") or stored_name)


@api.route("/batch")
class ServiceBatch(Resource):
    @api.doc("batch_get_services", description="""
        批量获取微服务接口，通过服务ID列表一次性获取多个服务的信息。
        
        该接口具有以下特点：
        - 支持一次性获取多个服务信息，提高性能
        - 最多支持一次获取100个服务
        - 会返回成功获取的服务列表和不存在的服务ID列表
        - 服务按输入ID的顺序返回
        - 自动去重，重复的ID只会返回一次
        
        请求体示例：
        {
            "ids": ["service-id-1", "service-id-2", "service-id-3"]
        }
        
        响应示例：
        {
            "status": "success",
            "message": "批量获取微服务成功",
            "total": 2,
            "services": [
                {服务1信息},
                {服务2信息}
            ],
            "notFound": ["service-id-3"]
        }
    """)
    @api.expect(batch_request_model)
    @api.marshal_with(batch_response_model, code=200)
    @api.response(400, "Invalid input", error_response)
    @api.response(500, "Server error", error_response)
    def post(self):
        """批量获取微服务"""
        data = request.get_json()

        if not data:
            return {"status": "error", "message": "缺少请求数据"}, 400

        service_ids = data.get("ids")
        if not service_ids:
            return {"status": "error", "message": "服务ID列表不能为空"}, 400

        if not isinstance(service_ids, list):
            return {"status": "error", "message": "服务ID列表必须是数组格式"}, 400

        if len(service_ids) == 0:
            return {"status": "error", "message": "服务ID列表不能为空"}, 400

        if len(service_ids) > 100:
            return {"status": "error", "message": "一次最多只能获取100个服务"}, 400

        # 检查所有ID是否为字符串
        for service_id in service_ids:
            if not isinstance(service_id, str) or not service_id.strip():
                return {"status": "error", "message": "服务ID必须是非空字符串"}, 400

        try:
            services, not_found_ids = service_service.get_services_by_ids(service_ids)
            visible = _visible_services(services)
            hidden_ids = [item["id"] for item in services if item not in visible]
            services = visible
            not_found_ids = list(dict.fromkeys([*not_found_ids, *hidden_ids]))
            
            message = "批量获取微服务成功"
            if not_found_ids:
                message += f"，其中{len(not_found_ids)}个服务不存在"
            
            return {
                "status": "success",
                "message": message,
                "total": len(services),
                "services": services,
                "notFound": not_found_ids
            }, 200
        except ServiceServiceError as e:
            return {"status": "error", "message": str(e)}, 500


@api.route("/<string:id>/delete")
@api.param("id", "微服务ID")
@api.response(404, "Service not found", error_response)
class ServiceDeleteResource(Resource):
    @api.doc("delete_service")
    @api.marshal_with(simple_response, code=200)
    @api.response(404, "Service not found", error_response)
    def get(self, id):
        """删除指定ID的微服务"""
        try:
            result = service_service.delete_service(id)
            if result:
                return {
                    "status": "success", 
                    "message": "微服务删除成功"
                }, 200
            return {"status": "error", "message": "微服务删除失败"}, 500
        except ServiceServiceError as e:
            return {"status": "error", "message": str(e)}, 404


@api.route("/<string:id>/deploy")
@api.param("id", "微服务ID")
@api.response(404, "Service not found", error_response)
class ServiceDeployResource(Resource):
    @api.doc("deploy_service")
    @api.marshal_with(simple_response, code=200)
    @api.response(404, "Service not found", error_response)
    def get(self, id):
        """部署指定ID的微服务"""
        user, err = _require_login_user()
        if err:
            return err
        try:
            existing = service_service.get_service_by_id(id)
        except ServiceServiceError as e:
            return {"status": "error", "message": str(e)}, 404
        if not _can_manage_service(user, existing):
            return {"status": "error", "message": "无权部署此成果"}, 403
        try:
            result = service_service.deploy_service(id)
            if result:
                return {
                    "status": "success", 
                    "message": "微服务部署已启动，正在部署中..."
                }, 200
            return {"status": "error", "message": "微服务部署失败"}, 500
        except ServiceServiceError as e:
            return {"status": "error", "message": str(e)}, 404


@api.route("/<string:id>/stop")
@api.param("id", "微服务ID")
@api.response(404, "Service not found", error_response)
class ServiceStopResource(Resource):
    @api.doc("stop_service")
    @api.marshal_with(simple_response, code=200)
    @api.response(404, "Service not found", error_response)
    def get(self, id):
        """停止指定ID的微服务"""
        user, err = _require_login_user()
        if err:
            return err
        try:
            existing = service_service.get_service_by_id(id)
        except ServiceServiceError as e:
            return {"status": "error", "message": str(e)}, 404
        if not _can_manage_service(user, existing):
            return {"status": "error", "message": "无权停止此成果"}, 403
        try:
            result = service_service.stop_service(id)
            if result:
                return {
                    "status": "success", 
                    "message": "微服务停止成功"
                }, 200
            return {"status": "error", "message": "微服务停止失败"}, 500
        except ServiceServiceError as e:
            return {"status": "error", "message": str(e)}, 404


# 定义文件上传参数
upload_parser = api.parser()
upload_parser.add_argument('file', location='files', type=FileStorage, required=True, help='ZIP压缩文件')
upload_parser.add_argument('name', location='form', type=str, required=True, help='服务名称')
upload_parser.add_argument('attribute', location='form', type=str, required=False, help='服务属性')
upload_parser.add_argument('type', location='form', type=str, required=False, help='服务类型')
upload_parser.add_argument('domain', location='form', type=str, required=False, help='领域')
upload_parser.add_argument('industry', location='form', type=str, required=False, help='行业')
upload_parser.add_argument('scenario', location='form', type=str, required=False, help='场景')
upload_parser.add_argument('technology', location='form', type=str, required=False, help='技术')
upload_parser.add_argument('network', location='form', type=str, required=False, help='网络类型')
upload_parser.add_argument('port', location='form', type=str, required=False, help='端口映射')
upload_parser.add_argument('volume', location='form', type=str, required=False, help='数据卷映射')
upload_parser.add_argument('number', location='form', type=int, required=False, help='服务调用次数')
upload_parser.add_argument('norm', location='form', type=str, required=False, help='规范评分JSON字符串')
upload_parser.add_argument('source', location='form', type=str, required=False, help='来源信息JSON字符串')
upload_parser.add_argument('apiList', location='form', type=str, required=False, help='API列表JSON字符串')


@api.route("/upload")
class ServiceUpload(Resource):
    @api.doc("upload_and_deploy_service", description="""
        上传ZIP文件并部署微服务
        
        该接口接收一个ZIP压缩文件和服务元数据，完成以下操作：
        1. 创建服务记录（初始状态：deploying）
        2. 解压ZIP文件并找到项目根目录（包含docker-compose.yml）
        3. 自动分配可用端口（27000-28000范围）
        4. 修改docker-compose.yml中的端口映射
        5. 使用docker-compose部署服务
        6. 根据部署结果更新服务状态（pre_release_unrated/error）
        
        ZIP文件要求：
        - 必须包含docker-compose.yml文件
        - 必须包含Dockerfile文件
        - 结构类似从GitHub下载的代码仓库
        
        表单参数：
        - file: ZIP文件（必需）
        - name: 服务名称（必需）
        - attribute: 服务属性（可选，默认：non_intelligent）
        - type: 服务类型（可选，默认：atomic）
        - domain: 领域（可选，默认：aml）
        - norm: 规范评分（可选，JSON字符串）
        - source: 来源信息（可选，JSON字符串）
        - apiList: API列表（可选，JSON字符串）
        
        注意：
        - 部署是异步进行的，接口会立即返回
        - 可通过查询服务接口获取最新状态
        - 端口会自动分配，无需手动指定
    """)
    @api.expect(upload_parser)
    @api.marshal_with(service_response, code=201)
    @api.response(400, "Invalid input", error_response)
    @api.response(401, "Unauthorized", error_response)
    @api.response(500, "Server error", error_response)
    def post(self):
        """上传ZIP文件并部署微服务（需登录）"""
        user, err = _require_login_user()
        if err:
            return err

        args = upload_parser.parse_args()
        
        # 获取ZIP文件
        zip_file = args['file']
        if not zip_file:
            return {"status": "error", "message": "缺少ZIP文件"}, 400
        
        # 验证文件类型
        if not zip_file.filename.endswith('.zip'):
            return {"status": "error", "message": "只支持ZIP格式的压缩文件"}, 400
        
        # 验证文件大小（100MB限制）
        zip_file.seek(0, 2)  # 移到文件末尾
        file_size = zip_file.tell()
        zip_file.seek(0)  # 重置到开头
        
        max_size = 100 * 1024 * 1024  # 100MB
        if file_size > max_size:
            return {"status": "error", "message": f"文件大小超过限制（最大100MB）"}, 400
        
        # 构建服务数据
        service_data = {
            'name': args['name']
        }
        
        # 添加可选字段
        optional_fields = ['attribute', 'type', 'domain', 'industry', 'scenario', 
                          'technology', 'network', 'port', 'volume', 'number']
        for field in optional_fields:
            if args.get(field):
                service_data[field] = args[field]
        
        # 解析JSON字符串字段
        try:
            if args.get('norm'):
                service_data['norm'] = json.loads(args['norm'])
            if args.get('source'):
                service_data['source'] = json.loads(args['source'])
            if args.get('apiList'):
                service_data['apiList'] = json.loads(args['apiList'])
        except json.JSONDecodeError as e:
            return {"status": "error", "message": f"JSON格式错误: {str(e)}"}, 400

        service_data["creator_id"] = user.id

        # 调用服务层处理
        try:
            service = service_service.upload_and_deploy_service(zip_file, service_data)
            return {
                "status": "success",
                "message": "微服务上传成功，正在部署中...",
                "service": service
            }, 201
        except ServiceServiceError as e:
            return {"status": "error", "message": str(e)}, 400


# 定义清理响应模型
cleanup_response = api.model(
    "CleanupResponse",
    {
        "status": fields.String(description="响应状态"),
        "message": fields.String(description="响应消息"),
        "summary": fields.Raw(description="清理统计信息"),
        "details": fields.Raw(description="详细清理结果")
    }
)


@api.route("/cleanup/all")
class ServiceCleanupAll(Resource):
    @api.doc("cleanup_all_services", description="""
        清理所有通过上传功能部署的服务
        
        ⚠️ **危险操作！** 此接口会：
        1. 停止并删除所有以 svc_ 开头的Docker容器
        2. 删除所有以 svc_ 开头的Docker网络
        3. 删除所有服务文件（/data/ioeb_services）
        4. **清空数据库中的所有服务记录**
        5. 可选：删除服务使用的Docker镜像
        
        此操作**不可逆**，请谨慎使用！
        
        建议使用场景：
        - 测试环境清理
        - 开发环境重置
        - 批量删除所有上传的服务
        
        Query参数：
        - delete_images: 是否删除Docker镜像（默认false）
        - confirm: 必须传入"yes"才能执行（安全确认）
        
        示例：
        DELETE /api/services/cleanup/all?confirm=yes&delete_images=false
    """)
    @api.param("confirm", "确认删除（必须为'yes'）", required=True, type=str)
    @api.param("delete_images", "是否删除Docker镜像（默认false）", required=False, type=bool, default=False)
    @api.marshal_with(cleanup_response, code=200)
    @api.response(400, "Invalid input", error_response)
    @api.response(403, "Confirmation required", error_response)
    @api.response(500, "Server error", error_response)
    def delete(self):
        """清理所有上传的服务（危险操作）"""
        # 安全确认
        confirm = request.args.get('confirm', '').lower()
        if confirm != 'yes':
            return {
                "status": "error",
                "message": "请通过 confirm=yes 参数确认此危险操作"
            }, 403
        
        # 是否删除镜像
        delete_images = request.args.get('delete_images', 'false').lower() == 'true'
        
        try:
            # 执行清理
            result = service_service.cleanup_all_uploaded_services(delete_images=delete_images)
            
            summary = result.get('summary', {})
            
            message = (
                f"清理完成！"
                f"容器: {summary.get('containers_removed', 0)}, "
                f"网络: {summary.get('networks_removed', 0)}, "
                f"镜像: {summary.get('images_removed', 0)}, "
                f"目录: {summary.get('directories_removed', 0)}, "
                f"数据库记录: {summary.get('database_records_deleted', 0)}"
            )
            
            if summary.get('total_errors', 0) > 0:
                message += f" (有 {summary['total_errors']} 个错误)"
            
            return {
                "status": "success",
                "message": message,
                "summary": summary,
                "details": result
            }, 200
            
        except ServiceServiceError as e:
            return {"status": "error", "message": str(e)}, 500 


# ========== 成果关系管理API ==========

@api.route("/user/<string:relation_type>")
class UserServiceRelationList(Resource):
    @api.doc("get_user_services_by_relation", description="获取用户的指定类型成果列表")
    @api.param("relation_type", "关系类型：developed/purchased/interested", required=True)
    @api.response(200, "Success")
    @api.response(400, "Invalid relation type", error_response)
    @api.response(500, "Server error", error_response)
    def get(self, relation_type):
        """获取用户的指定类型成果列表"""
        # 验证关系类型
        if relation_type not in ['developed', 'purchased', 'interested']:
            return {"status": "error", "message": "无效的关系类型"}, 400

        # 获取当前用户
        user = get_request_user()
        if not user:
            return {"status": "error", "message": "未登录"}, 401

        try:
            services = user_service_relation_service.get_user_services_by_relation(
                user.id, relation_type
            )
            services = _visible_services(services)
            # 兼容前端期望的 services 字段（而非 data）
            return {
                "status": "success",
                "message": "获取成果列表成功",
                "total": len(services),
                "services": services,
            }, 200

        except UserServiceRelationError as e:
            return {"status": "error", "message": str(e)}, 500


@api.route("/<string:service_id>/relation")
class UserServiceRelationResource(Resource):
    @api.doc("add_service_relation", description="添加成果关系（标记为感兴趣）")
    @api.expect(api.model("AddRelationRequest", {
        "relation_type": fields.String(required=True, description="关系类型")
    }))
    @api.response(200, "Success")
    @api.response(400, "Invalid input", error_response)
    @api.response(500, "Server error", error_response)
    def post(self, service_id):
        """添加成果关系"""
        # 获取当前用户
        user = get_request_user()
        if not user:
            return {"status": "error", "message": "未登录"}, 401

        # 获取请求参数（兼容 camelCase 和 snake_case）
        data = request.get_json() or {}
        relation_type = data.get('relationType') or data.get('relation_type')

        if not relation_type or relation_type not in ['interested', 'purchased']:
            return {"status": "error", "message": "无效的关系类型"}, 400

        try:
            relation = user_service_relation_service.add_service_relation(
                user.id, service_id, relation_type
            )
            return {"status": "success", "message": "操作成功", "data": relation.to_dict()}, 200

        except UserServiceRelationError as e:
            return {"status": "error", "message": str(e)}, 500

    @api.doc("remove_service_relation", description="删除成果关系（取消感兴趣）")
    @api.param("relation_type", "关系类型（可选）")
    @api.response(200, "Success")
    @api.response(400, "Invalid input", error_response)
    @api.response(500, "Server error", error_response)
    def delete(self, service_id):
        """删除成果关系"""
        # 获取当前用户
        user = get_request_user()
        if not user:
            return {"status": "error", "message": "未登录"}, 401

        # 获取关系类型（可选）
        relation_type = request.args.get('relation_type')

        try:
            success = user_service_relation_service.remove_service_relation(
                user.id, service_id, relation_type
            )
            if success:
                return {"status": "success", "message": "关系已删除"}, 200
            else:
                return {"status": "error", "message": "关系不存在"}, 404

        except UserServiceRelationError as e:
            return {"status": "error", "message": str(e)}, 500


# ========== 成果销售管理API ==========

@api.route("/<string:service_id>/publish-sale")
class ServicePublishSale(Resource):
    @api.doc("publish_service_sale", description="发布销售信息")
    @api.expect(api.model("PublishSaleRequest", {
        "price": fields.Float(required=True, description="销售价格"),
        "description": fields.String(description="销售说明")
    }))
    @api.response(200, "Success")
    @api.response(400, "Invalid input", error_response)
    @api.response(500, "Server error", error_response)
    def post(self, service_id):
        """发布销售信息"""
        # 获取当前用户
        user = get_request_user()
        if not user:
            return {"status": "error", "message": "未登录"}, 401

        # 获取请求参数
        data = request.get_json()
        price = data.get('price')
        description = data.get('description', '')

        if price is None or price < 0:
            return {"status": "error", "message": "价格无效"}, 400

        try:
            service = service_sale_service.publish_service_sale(
                service_id, price, description
            )
            return {"status": "success", "data": service.to_dict()}, 200

        except ServiceSaleError as e:
            return {"status": "error", "message": str(e)}, 500


@api.route("/<string:service_id>/sale-info")
class ServiceSaleInfo(Resource):
    @api.doc("get_service_sale_info", description="获取销售信息")
    @api.response(200, "Success")
    @api.response(404, "Not found", error_response)
    @api.response(500, "Server error", error_response)
    def get(self, service_id):
        """获取销售信息"""
        try:
            sale_info = service_sale_service.get_service_sale_info(service_id)
            return {"status": "success", "data": sale_info}, 200

        except ServiceSaleError as e:
            return {"status": "error", "message": str(e)}, 500

    @api.doc("update_service_sale_info", description="更新销售信息")
    @api.expect(api.model("UpdateSaleRequest", {
        "price": fields.Float(description="销售价格"),
        "description": fields.String(description="销售说明")
    }))
    @api.response(200, "Success")
    @api.response(400, "Invalid input", error_response)
    @api.response(500, "Server error", error_response)
    def put(self, service_id):
        """更新销售信息"""
        # 获取当前用户
        user = get_request_user()
        if not user:
            return {"status": "error", "message": "未登录"}, 401

        # 获取请求参数
        data = request.get_json()
        price = data.get('price')
        description = data.get('description')

        try:
            service = service_sale_service.update_service_sale_info(
                service_id, price, description
            )
            return {"status": "success", "data": service.to_dict()}, 200

        except ServiceSaleError as e:
            return {"status": "error", "message": str(e)}, 500


@api.route("/<string:service_id>/unpublish-sale")
class ServiceUnpublishSale(Resource):
    @api.doc("unpublish_service_sale", description="下架销售")
    @api.response(200, "Success")
    @api.response(404, "Not found", error_response)
    @api.response(500, "Server error", error_response)
    def delete(self, service_id):
        """下架销售"""
        # 获取当前用户
        user = get_request_user()
        if not user:
            return {"status": "error", "message": "未登录"}, 401

        try:
            service = service_sale_service.unpublish_service_sale(service_id)
            return {"status": "success", "data": service.to_dict()}, 200

        except ServiceSaleError as e:
            return {"status": "error", "message": str(e)}, 500 

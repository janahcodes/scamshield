# One VPC, two kinds of public subnet, no NAT gateway (a NAT gateway alone
# costs ~$33/month; tasks get public IPs instead and only accept traffic their
# security groups allow).
#
#   app subnets     - load balancer, API and verdict tasks
#   sandbox subnets - the browsers that open untrusted links. Their network
#                     ACL blocks every address inside the VPC, so a hijacked
#                     browser can reach the internet but none of our services.

resource "aws_vpc" "main" {
  cidr_block           = "10.50.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = local.name }
}

resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id
}

resource "aws_subnet" "app" {
  count                   = 2
  vpc_id                  = aws_vpc.main.id
  cidr_block              = cidrsubnet(aws_vpc.main.cidr_block, 8, 1 + count.index) # 10.50.1.0/24, 10.50.2.0/24
  availability_zone       = local.azs[count.index]
  map_public_ip_on_launch = true
  tags                    = { Name = "${local.name}-app-${count.index}" }
}

resource "aws_subnet" "sandbox" {
  count                   = 2
  vpc_id                  = aws_vpc.main.id
  cidr_block              = cidrsubnet(aws_vpc.main.cidr_block, 8, 101 + count.index) # 10.50.101.0/24, ...
  availability_zone       = local.azs[count.index]
  map_public_ip_on_launch = true
  tags                    = { Name = "${local.name}-sandbox-${count.index}" }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }
}

resource "aws_route_table_association" "app" {
  count          = 2
  subnet_id      = aws_subnet.app[count.index].id
  route_table_id = aws_route_table.public.id
}

resource "aws_route_table_association" "sandbox" {
  count          = 2
  subnet_id      = aws_subnet.sandbox[count.index].id
  route_table_id = aws_route_table.public.id
}

# Network ACLs are stateless, so return traffic needs its own inbound rule.
# (Traffic to the Amazon DNS resolver and the ECS credentials endpoint is not
# filtered by ACLs or security groups; the browser guard in sandbox/guard.py
# blocks the credentials endpoint at the browser.)
resource "aws_network_acl" "sandbox" {
  vpc_id     = aws_vpc.main.id
  subnet_ids = aws_subnet.sandbox[*].id

  # Outbound: nothing inside the VPC; web ports to the internet.
  egress {
    rule_no    = 10
    action     = "deny"
    protocol   = "-1"
    cidr_block = aws_vpc.main.cidr_block
    from_port  = 0
    to_port    = 0
  }
  egress {
    rule_no    = 20
    action     = "allow"
    protocol   = "tcp"
    cidr_block = "0.0.0.0/0"
    from_port  = 80
    to_port    = 80
  }
  egress {
    rule_no    = 30
    action     = "allow"
    protocol   = "tcp"
    cidr_block = "0.0.0.0/0"
    from_port  = 443
    to_port    = 443
  }

  # Inbound: nothing from inside the VPC; replies to our own connections.
  ingress {
    rule_no    = 10
    action     = "deny"
    protocol   = "-1"
    cidr_block = aws_vpc.main.cidr_block
    from_port  = 0
    to_port    = 0
  }
  ingress {
    rule_no    = 20
    action     = "allow"
    protocol   = "tcp"
    cidr_block = "0.0.0.0/0"
    from_port  = 1024
    to_port    = 65535
  }

  tags = { Name = "${local.name}-sandbox" }
}

# ---------------------------------------------------------- security groups
resource "aws_security_group" "alb" {
  name   = "${local.name}-alb"
  vpc_id = aws_vpc.main.id
  ingress {
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  ingress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  egress {
    from_port   = 8000
    to_port     = 8000
    protocol    = "tcp"
    cidr_blocks = [aws_vpc.main.cidr_block]
  }
}

resource "aws_security_group" "api" {
  name   = "${local.name}-api"
  vpc_id = aws_vpc.main.id
  ingress {
    description     = "only from the load balancer"
    from_port       = 8000
    to_port         = 8000
    protocol        = "tcp"
    security_groups = [aws_security_group.alb.id]
  }
  egress {
    description = "AWS APIs (HTTPS)"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_security_group" "verdict" {
  name   = "${local.name}-verdict"
  vpc_id = aws_vpc.main.id
  egress {
    description = "AWS APIs, Bedrock, RDAP, phishing feed (HTTPS)"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_security_group" "sandbox" {
  name   = "${local.name}-sandbox"
  vpc_id = aws_vpc.main.id
  # No ingress at all. Egress web ports only: no SMTP, SSH, databases...
  egress {
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  egress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}
